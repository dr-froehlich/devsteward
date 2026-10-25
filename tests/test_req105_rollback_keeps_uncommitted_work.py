"""REQ-105 — a failed steward command leaves uncommitted work as it found it.

REQ-049's rollback restored ``HEAD`` alone (``git reset --hard <entry HEAD>``). In this
workflow a command rarely starts on a clean tree — a develop session leaves its whole work
uncommitted for ``steward checkpoint`` — so a failure reverted that work as if it were the
command's own mess, and after the land's whole-tree ``git add -A`` it deleted new files too.
The rollback now restores ``HEAD``, the index and the working tree as they were at entry.

Real git throughout, no mocks deciding: the failures are a plain exception from the body, a
real ``pre-commit`` hook that exits 1, and an injected failure of the restore itself.

* **AC1** ``test_rollback_restores_entry_head_index_and_worktree``
* **AC2** ``test_failed_checkpoint_commit_keeps_the_session_work``
* **AC3** ``test_failed_restore_names_the_entry_snapshot``
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from devsteward.cli import main
from devsteward.core.errors import RecoverableError
from devsteward.core.git import GitCli
from devsteward.core.ledger import Ledger
from devsteward.core.model import StepStatus
from devsteward.core.transaction import transaction

from test_req087_north_star_bootstrap import _bootstrapped

FILES = ("A", "B", "C")


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout


def _repo(root: Path) -> Path:
    """A repo on ``dev`` with A and B committed and D ignored."""
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "dev")
    _git(root, "config", "user.email", "req105@devsteward.test")
    _git(root, "config", "user.name", "DevSteward REQ-105 Test")
    (root / "A").write_text("a committed\n", encoding="utf-8")
    (root / "B").write_text("b committed\n", encoding="utf-8")
    (root / ".gitignore").write_text("D\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _dirty_entry(root: Path) -> None:
    """The entry state of AC1: A modified, B staged with a further unstaged change on top,
    C untracked, D ignored."""
    (root / "A").write_text("a uncommitted\n", encoding="utf-8")
    (root / "B").write_text("b staged\n", encoding="utf-8")
    _git(root, "add", "B")
    (root / "B").write_text("b staged, then edited further\n", encoding="utf-8")
    (root / "C").write_text("c untracked\n", encoding="utf-8")
    (root / "D").write_text("d ignored\n", encoding="utf-8")


def _state(root: Path) -> dict:
    """Everything the restore must reproduce."""
    return {
        "head": _git(root, "rev-parse", "HEAD").strip(),
        "files": {f: (root / f).read_bytes() for f in FILES if (root / f).exists()},
        "cached": _git(root, "diff", "--cached"),
        "porcelain": _git(root, "status", "--porcelain"),
    }


def _index_bytes(root: Path) -> bytes:
    return (root / _git(root, "rev-parse", "--git-path", "index").strip()).read_bytes()


def _failing_body(root: Path, entry: dict | None = None, index: bytes | None = None) -> None:
    """The command's mutation: rewrite A, stage and commit everything, create and stage E,
    then fail. With ``entry``, first prove the snapshot left the tree alone (Decision 4)."""
    if entry is not None:
        # The index file first: the `git status` inside _state may refresh it on its own.
        assert _index_bytes(root) == index, "taking the snapshot rewrote the index file"
        assert _state(root) == entry, "taking the snapshot changed the repo"
    (root / "A").write_text("a written by the command\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "the command's commit")
    (root / "E").write_text("e created by the command\n", encoding="utf-8")
    _git(root, "add", "E")
    raise RuntimeError("injected failure")


# -- AC1 -------------------------------------------------------------------------


def test_rollback_restores_entry_head_index_and_worktree(tmp_path):
    """AC1: a failure inside ``transaction()`` puts HEAD, the index and the working tree back
    to the entry state — the uncommitted work included — and says so truthfully; over a clean
    entry tree it ends exactly at the entry commit, as before REQ-105."""
    root = _repo(tmp_path / "dirty")
    _dirty_entry(root)
    entry = _state(root)
    index = _index_bytes(root)
    d_before = (root / "D").stat()

    with pytest.raises(RecoverableError) as exc:
        with transaction(GitCli(root), label="probe"):
            _failing_body(root, entry, index)

    assert isinstance(exc.value.__cause__, RuntimeError)
    after = _state(root)
    assert after["head"] == entry["head"], "the command's commit is still on the branch"
    assert after["files"] == entry["files"], "A, B or C lost its entry content"
    assert after["cached"] == entry["cached"], "the index does not stage what it did at entry"
    assert after["porcelain"] == entry["porcelain"]
    assert _git(root, "show", ":B") == "b staged\n", "B's staged change is no longer staged"
    assert "C" in _git(root, "ls-files", "--others", "--exclude-standard").split(), (
        "C is not untracked again"
    )
    d_after = (root / "D").stat()
    assert (root / "D").read_bytes() == b"d ignored\n"
    assert d_after.st_mtime_ns == d_before.st_mtime_ns, "the ignored file was rewritten"

    # Decision 6: the message tells the truth about what was restored.
    assert "back to how they were when the command started" in exc.value.recovery
    assert "uncommitted work" in exc.value.recovery
    assert "nothing was half-applied" not in exc.value.recovery

    # Control: the same body over a clean entry tree — exactly the entry commit, as today.
    clean = _repo(tmp_path / "clean")
    clean_head = _git(clean, "rev-parse", "HEAD").strip()
    with pytest.raises(RecoverableError):
        with transaction(GitCli(clean), label="probe"):
            _failing_body(clean)
    assert _git(clean, "rev-parse", "HEAD").strip() == clean_head
    assert _git(clean, "status", "--porcelain", "--ignored") == ""


# -- AC2 -------------------------------------------------------------------------


def test_failed_checkpoint_commit_keeps_the_session_work(tmp_path, monkeypatch):
    """AC2: through the real land. A ``pre-commit`` hook refuses the checkpoint's code commit;
    the session's uncommitted work — a modified tracked file and a new one — is exactly as it
    was, and once the hook is gone the same ``steward checkpoint`` lands it in one commit."""
    project = _bootstrapped(tmp_path)
    src = project / "src"
    src.mkdir()
    (src / "app.py").write_text('GREETING = "hello"\n', encoding="utf-8")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "a tracked source file")

    # The develop session's work, left uncommitted for the checkpoint (/advance).
    (src / "app.py").write_text('GREETING = "hello, world"\n', encoding="utf-8")
    (src / "helper.py").write_text("def shout(s):\n    return s.upper()\n", encoding="utf-8")
    work = {p: p.read_bytes() for p in (src / "app.py", src / "helper.py")}
    head = _git(project, "rev-parse", "HEAD").strip()

    # A real git failure at the land's commit: a hook that refuses every commit. Pin the hooks
    # path locally so a global core.hooksPath cannot route around it.
    hook = project / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'refused by REQ-105 test hook' >&2\nexit 1\n")
    hook.chmod(0o755)
    _git(project, "config", "core.hooksPath", ".git/hooks")

    monkeypatch.chdir(project)
    failed = CliRunner().invoke(main, ["checkpoint", "REQ-001", "develop"])
    assert failed.exit_code != 0, failed.output
    assert "'commit'" in failed.stderr, f"the failure was not the code commit:\n{failed.stderr}"
    assert "recovery:" in failed.stderr
    assert "back to how they were when the command started" in failed.stderr

    for path, content in work.items():
        assert path.is_file(), f"{path.name} was deleted by the rollback"
        assert path.read_bytes() == content, f"{path.name} lost the session's work"
    assert _git(project, "rev-parse", "HEAD").strip() == head
    assert Ledger(project).status_of("REQ-001:develop") is not StepStatus.DONE
    status = CliRunner().invoke(main, ["status"])
    assert status.exit_code == 0, status.output
    (line,) = [ln for ln in status.output.splitlines() if "REQ-001:develop" in ln]
    assert "done" not in line, f"the step shows done after a failed land: {line}"

    # The cause removed, the same command lands the same work.
    hook.unlink()
    landed = CliRunner().invoke(main, ["checkpoint", "REQ-001", "develop"])
    assert landed.exit_code == 0, landed.output
    assert Ledger(project).status_of("REQ-001:develop") is StepStatus.DONE
    code_commit = _git(project, "log", "-1", "--format=%H", "--", "src/app.py").strip()
    touched = set(_git(project, "show", "--name-only", "--format=", code_commit).split())
    assert {"src/app.py", "src/helper.py", "docs/requirements/REQ-001.md"} <= touched, (
        f"the session's work did not land in one commit: {sorted(touched)}"
    )
    for path, content in work.items():
        assert _git(project, "show", f"{code_commit}:{path.relative_to(project).as_posix()}") \
            == content.decode("utf-8")
    assert _git(project, "status", "--porcelain").strip() == ""


# -- AC3 -------------------------------------------------------------------------


class _RestoreFailsGitCli(GitCli):
    """A real :class:`GitCli` whose first ``read-tree`` raises — the restore fails right after
    its ``reset --hard``, the worst moment: the entry-untracked file is already gone."""

    def _run(self, *args: str, **kwargs) -> subprocess.CompletedProcess:
        if args and args[0] == "read-tree":
            raise subprocess.CalledProcessError(1, ["git", *args], "", "injected restore failure")
        return super()._run(*args, **kwargs)


def test_failed_restore_names_the_entry_snapshot(tmp_path):
    """AC3: when the restore itself fails, the error names the git object holding the entry
    state and the command to get it back; running that command reproduces the entry content
    of the modified, the staged and the untracked file, and the entry index."""
    root = _repo(tmp_path / "repo")
    _dirty_entry(root)
    entry = _state(root)

    with pytest.raises(RecoverableError) as exc:
        with transaction(_RestoreFailsGitCli(root), label="probe"):
            _failing_body(root)

    assert isinstance(exc.value.__cause__, RuntimeError)
    assert "restoring the state it started from failed too" in str(exc.value)
    assert not (root / "C").exists(), "the injected failure did not strike after the reset"

    named = re.search(r"working tree in object ([0-9a-f]{40})", exc.value.recovery)
    assert named, f"no object named: {exc.value.recovery}"
    assert _git(root, "cat-file", "-t", named.group(1)).strip() == "tree"
    command = re.search(r"`(git [^`]+)`", exc.value.recovery)
    assert command, f"no recovery command: {exc.value.recovery}"
    assert named.group(1) in command.group(1)

    subprocess.run(command.group(1), shell=True, cwd=root, check=True, capture_output=True)

    after = _state(root)
    assert after["files"] == entry["files"], "the recovery command did not bring A, B, C back"
    assert after["cached"] == entry["cached"]
    assert after["head"] == entry["head"]
