"""The :class:`GitTopology` implementation that shells out to real ``git``.

Trunk-based (REQ-048): all work lands on the integration branch (`dev`). The engine never
creates a feature branch, never switches, and never spins up a worktree — so this seam
collapses to three operations: read the current branch (the only remaining guard is "never
commit on `main`"), commit the code, and commit the ledger. The two commits are kept
separate — code (+ REQ frontmatter flip + index row, same-commit discipline) excludes
``.devsteward/``; the ledger advance is its own ``.devsteward/``-only commit — so the code
history stays independent of the cursor and a commit can be checked for self-sufficiency
(REQ-050). :class:`GitCli` is the real implementation; ``conftest`` supplies an in-memory
fake so the loop runs without a real checkout.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path


def _parse_status_paths(z: str) -> set[str]:
    """The set of paths in a ``git status --porcelain -z`` payload.

    Each record is ``XY<space>PATH``; a rename/copy (``R``/``C`` in the status field) carries
    the source path as a separate trailing NUL-token, which is counted too. ``-z`` means the
    paths are literal (never quoted), so no unescaping is needed."""
    paths: set[str] = set()
    tokens = z.split("\0")
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok:
            i += 1
            continue
        status, path = tok[:2], tok[3:]
        paths.add(path)
        if "R" in status or "C" in status:
            # A rename/copy record is followed by its source path in the next token.
            i += 1
            if i < len(tokens) and tokens[i]:
                paths.add(tokens[i])
        i += 1
    return paths


@dataclass(frozen=True)
class Snapshot:
    """The state a mutating command started from, held as git objects (REQ-105).

    ``head`` is the entry commit, ``index_tree`` what the index staged, ``worktree_tree`` every
    non-ignored file in the working tree, tracked or not. The transaction boundary restores it
    when a command fails, so the operator's and the session's uncommitted work survive."""

    head: str
    index_tree: str
    worktree_tree: str

    def restore_argv(self) -> list[list[str]]:
        """The ``git`` commands that put this state back, in order.

        :meth:`GitCli.restore` runs exactly these, and the boundary prints them when that fails
        (REQ-105 Decision 5), so the two can never disagree. ``reset --hard`` is the old
        rollback (commits off the branch, tracked files at ``head``); the first ``read-tree``
        lays the entry working tree back on top — files deleted at entry go again, an
        untracked one is written back; the second restores what the index staged, keeping the
        stat info where the content matches. All three are plumbing or ``reset``, so no hook
        runs during a rollback."""
        return [
            ["reset", "--hard", self.head],
            ["read-tree", "--reset", "-u", self.worktree_tree],
            ["read-tree", "--reset", self.index_tree],
        ]

    def recovery_command(self) -> str:
        """:meth:`restore_argv` as one shell line for the operator."""
        return " && ".join("git " + " ".join(argv) for argv in self.restore_argv())


class GitCli:
    """A :class:`devsteward.core.seams.GitTopology` backed by the ``git`` CLI."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _run(
        self, *args: str, check: bool = False, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=check,
            env=env,
        )

    def current_branch(self) -> str:
        """The checked-out branch, or ``"HEAD"`` when detached (never a real branch)."""
        return self._run("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    def head_sha(self) -> str:
        """The current ``HEAD`` commit sha, or ``""`` when there is no commit yet."""
        return self._run("rev-parse", "HEAD").stdout.strip()

    def snapshot(self) -> Snapshot | None:
        """The state a mutating command starts from, for the transaction boundary to restore
        on failure (REQ-105). ``None`` when there is no commit yet, or when git cannot take it
        (an index with unmerged entries fails ``write-tree``): the boundary then rolls nothing
        back rather than reset to a state it never saved.

        Taking it touches nothing (Decision 4). Both trees are written through a **copy** of
        the index, so the only writes are objects: no ref, and neither the real index nor the
        working tree changes — ``write-tree`` on the real index would take ``index.lock`` and
        rewrite its cache-tree. ``copy2`` keeps the index file's mtime, so git's racy-clean
        check judges the stat cache exactly as it would on the real index (the REQ-088
        lesson). ``add -A`` honours ``.gitignore``: ignored files are not in the snapshot and
        the restore never touches them. ``git stash create`` does neither: it writes the real
        index and leaves untracked files out."""
        head = self.head_sha()
        if not head:
            return None
        index = self.root / self._run("rev-parse", "--git-path", "index").stdout.strip()
        with tempfile.TemporaryDirectory(prefix="devsteward-snapshot-") as tmp:
            scratch = Path(tmp) / "index"
            env = {**os.environ, "GIT_INDEX_FILE": str(scratch)}
            try:
                if index.is_file():
                    shutil.copy2(index, scratch)
                index_tree = self._run("write-tree", check=True, env=env).stdout.strip()
                self._run("add", "-A", check=True, env=env)
                worktree_tree = self._run("write-tree", check=True, env=env).stdout.strip()
            except (subprocess.CalledProcessError, OSError):
                return None
        return Snapshot(head=head, index_tree=index_tree, worktree_tree=worktree_tree)

    def restore(self, snapshot: Snapshot) -> None:
        """Put ``HEAD``, the index and the working tree back to ``snapshot`` (REQ-105).

        Undoes what the command did — its commits leave the branch, the tracked files it
        wrote get their entry content — and keeps what was there before it: a modified file,
        a staged change (with any further unstaged change on top), an untracked file. A file
        the command created and staged is deleted, one it never staged stays, as before
        REQ-105 (Decision 3). Raises on the first failing command; the boundary then names
        ``snapshot`` and :meth:`Snapshot.recovery_command`."""
        for argv in snapshot.restore_argv():
            self._run(*argv, check=True)

    def dirty_paths(self) -> set[str]:
        """The set of code paths dirty relative to ``HEAD`` (staged or unstaged, tracked or
        untracked), ``.devsteward/`` excluded — read by the post-land clean-tree assertion
        (REQ-077 guard, kept by REQ-079): after the code commit nothing may remain dirty."""
        out = self._run(
            "status", "--porcelain", "-z", "--", ":(exclude).devsteward"
        ).stdout
        return _parse_status_paths(out)

    def _stage_code(self, force_paths: Iterable[Path | str] = ()) -> None:
        """Stage the **whole dirty tree** (never ``.devsteward/``) for the commit or
        write-tree — modified tracked files and untracked new files alike (REQ-079).

        This is deliberately unscoped. REQ-076's boundary-delta subtraction ("dirty at the
        transaction boundary = a concurrent stranger's") misfiled the engine's own flip
        writes (FlowSteward REQ-098/099) and the step's own prior failed attempts on the
        ``steward repeat`` path (FlowSteward REQ-103 — 1 of 10 files committed); REQ-079
        subtracted the heuristic. Concurrency is doctrine, not machinery: one engine
        session per repo at a time.

        ``force_paths`` names paths the caller just wrote and must stage **content-blind**
        (REQ-088 Cause B). ``git add -A`` decides what changed from the stat cache, comparing
        only *second*-granular mtime and size (git is built without ``USE_NSEC`` by default).
        The ``done`` flip is size-preserving on both surfaces — ``status: open`` → ``status:
        done`` and ``| OPEN |`` → ``| DONE |`` are 4 bytes either way — so when it lands in
        the same wall-clock second as the stat cached by the capture gate's earlier stage,
        git sees an identical ``(seconds, size)`` pair and stages **nothing**. Git's
        racy-clean content-check does not rescue it: that only fires for an entry whose
        cached mtime is at or after the index file's own timestamp, and the capture-gate
        extract pushes the index write seconds past the flip. ``--renormalize`` re-reads the
        content and bypasses the stat shortcut entirely.

        Scoped to the caller's own writes on purpose: a repo-wide ``--renormalize`` would
        re-run clean filters over every tracked file and could stage unrelated line-ending
        normalization in a consumer repo. Everything else stays covered by REQ-077's
        post-land clean-tree assertion, which fails loudly rather than silently."""
        self._run("add", "-A", "--", ":(exclude).devsteward", check=True)
        rel = [self._relative(p) for p in force_paths if (self.root / p).exists()]
        if rel:
            self._run("add", "--renormalize", "--", *rel, check=True)

    def _relative(self, path: Path | str) -> str:
        """``path`` as a repo-relative POSIX string (absolute paths come from the seams).

        Callers filter to paths that exist first: ``git add --renormalize`` treats an
        unmatched pathspec as fatal, and a project with no index file would otherwise turn a
        benign absence into a hard land failure. An untracked path is fine — the whole-tree
        ``add -A`` has already staged it and ``--renormalize`` is a no-op over it."""
        p = Path(path)
        return (p.relative_to(self.root) if p.is_absolute() else p).as_posix()

    def commit_code(
        self, message: str, *, force_paths: Iterable[Path | str] = ()
    ) -> str | None:
        """Stage the whole dirty tree (never ``.devsteward/``) and commit. Returns the new
        sha, or ``None`` when there is nothing to commit.

        The code-carrying commit (code + REQ frontmatter ``done``-flip + index ``DONE``-sync,
        same-commit discipline) never carries the ledger — the cursor advances in its own
        trailing commit (:meth:`commit_ledger`), so the code history stays clean and a commit
        can be checked for green self-sufficiency (REQ-050)."""
        self._stage_code(force_paths)
        if not self._run("diff", "--cached", "--name-only").stdout.strip():
            return None
        self._run("commit", "-m", message, check=True)
        return self.head_sha()

    def file_at_head(self, relpath: str) -> str | None:
        """The committed contents of ``relpath`` at ``HEAD``, or ``None`` when it is not tracked
        there (or there is no commit yet). REQ-077: the marker↔ledger lint guard reads the
        **committed** marker, not the working tree — a flip written to the worktree but never
        committed looks consistent on disk and would mask the drift."""
        proc = self._run("show", f"HEAD:{relpath}")
        return proc.stdout if proc.returncode == 0 else None

    def write_code_tree(self) -> str | None:
        """Stage the code (:meth:`_stage_code`) and serialize the index to a tree object,
        returning its sha — the capture-gate mirror of :meth:`commit_code`.

        The REQ-063 self-check runs against this tree, so it must be built from the **same**
        staging routine ``commit_code`` uses — byte-identical whole tree — or the gate would
        certify a different tree than lands. ``None`` if the index serializes nothing."""
        self._stage_code()
        out = self._run("write-tree", check=True)
        return out.stdout.strip() or None

    def commit_ledger(self, message: str) -> str | None:
        """Stage and commit only ``.devsteward/`` (the cursor advance + any captured
        evidence). Returns the new sha, or ``None`` when the ledger is unchanged (so a clean
        ledger makes no empty commit)."""
        self._run("add", "-A", "--", ".devsteward", check=True)
        if not self._run("diff", "--cached", "--name-only").stdout.strip():
            return None
        self._run("commit", "-m", message, check=True)
        return self.head_sha()
