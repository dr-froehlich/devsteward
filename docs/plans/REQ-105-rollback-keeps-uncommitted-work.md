# REQ-105 — The transaction rollback restores the state at entry

Plan for `REQ-105:develop`. Requirement: `docs/requirements/REQ-105.md` (9 decisions, three
`regression` ACs, no concept phase, no System-Test phase). Engine change in one seam pair.

## The shape of the change

The seam method `GitTopology.reset_hard(sha)` is replaced by a pair:

| Method | What |
|---|---|
| `snapshot() -> Snapshot \| None` | On entry to `transaction()`: the entry `HEAD`, the entry **index** as a tree object, the entry **working tree** (every non-ignored file, tracked or not) as a tree object. `None` with no commit yet, or when git cannot take it. |
| `restore(snapshot)` | On an untyped failure: put `HEAD`, the index and the working tree back to it. |

`Snapshot` is a frozen dataclass in `devsteward/core/git.py` (`head`, `index_tree`,
`worktree_tree`). It owns the restore commands, so the commands `GitCli.restore` runs and the
commands the Decision 5 message prints are the same list, not two copies.

`head_sha()` stays (the commit methods return it); only its "the snapshot the transaction
restores" docstring changes.

## Taking the snapshot (Decision 4 — touches nothing)

```
copy2 <git-path index> → <tmpdir>/index          # mtime kept: git's racy-clean check judges the
GIT_INDEX_FILE=<tmp> git write-tree   → index_tree  #   stat cache exactly as on the real index
GIT_INDEX_FILE=<tmp> git add -A                    # honours .gitignore; writes blobs only
GIT_INDEX_FILE=<tmp> git write-tree   → worktree_tree
```

Only objects are written: no ref, and the real index and the working tree are never touched
(`write-tree` on the real index would take `index.lock` and rewrite its cache-tree extension,
which is why it runs on a copy). `git stash create` was not used: it refreshes and writes the
real index, and it does not cover untracked files (probe 2 of the REQ).

**When git cannot take it** (an index with unmerged entries makes `write-tree` fail; an
unreadable file makes `add -A` fail) `snapshot()` returns `None`, exactly like a repo with no
commit. On a later failure the boundary then **rolls nothing back** and says so: it never
destroys what it did not save. Refusing to start instead was considered and not taken: the
recovery verbs (`activate`, `rework`, `decision-answer`, the stale-validation reconcile) are
deliberately exempt from the mid-merge gate (REQ-049 AC3), and a snapshot refusal would add
that gate back through a side door.

## Restoring (Decision 1, 3)

```
git reset --hard <head>                  # today's rollback: commits off the branch, tracked files at HEAD
git read-tree --reset -u <worktree_tree> # lay the entry working tree back on top
git read-tree --reset <index_tree>       # and the entry index (stat info kept where content matches)
```

Probed in a scratch repo (git 2.53) against the AC1 shape plus extra cases:

- modified tracked file, staged change with a further unstaged change, untracked file, a
  tracked file deleted at entry: all back exactly, `git diff --cached` identical to entry;
- an ignored file: untouched (never in the index, so neither `read-tree` sees it);
- a file the body created and staged: deleted by the `reset --hard`, as today (Decision 3);
- a file the body created and never staged: left in place, as today (Decision 3);
- an entry-untracked file the body overwrote without staging: overwritten back to entry content;
- recovery from a messy state (`HEAD` moved, junk staged): the same three commands restore it.

All three are plumbing or `reset`, so no hook runs during a rollback (`git checkout -- paths`
would run `post-checkout`, whose exit status becomes checkout's).

A clean entry needs no special path: `worktree_tree == index_tree == HEAD^{tree}`, so the two
`read-tree` calls change nothing and the result is today's.

## Messages (Decision 5, 6)

- **Restored:** the message says `HEAD`, the index and the working tree are back to how they
  were when the command started, uncommitted work and the ledger included, and that a file the
  command created without staging stays in place. "Nothing was half-applied" is gone.
- **Restore failed:** names the working-tree object, the index object and the entry `HEAD`, and
  gives the three restore commands joined with `&&`, to run once the cause is cleared.
- **No snapshot:** nothing was rolled back; inspect `git status` / `git log`, fix, re-run.

## Files

| File | Change |
|---|---|
| `devsteward/core/git.py` | `Snapshot`; `GitCli.snapshot`, `GitCli.restore`; `_run` takes `env`; `reset_hard` removed |
| `devsteward/core/seams.py` | protocol: `snapshot`/`restore` replace `reset_hard` |
| `devsteward/core/transaction.py` | snapshot on entry, restore on failure, the three messages; docstrings corrected |
| `devsteward/core/errors.py` | `RecoverableError` / module docstring no longer claim "restored `ORIG_HEAD`", "the state is clean" |
| `tests/conftest.py` | `FakeGitTopology.snapshot`/`restore` (commit truncation kept, unused `resets` list dropped) |
| `tests/test_transaction_boundary.py` | `_FailingGitCli._run` passes the new `env` through |
| `tests/test_req105_rollback_keeps_uncommitted_work.py` | AC1–AC3 |

No caller changes: every `with transaction(...)` site gets the new guarantee. Caller comments
say "rolls the repo + ledger back to the pre-command snapshot", which is now literally true;
none repeats the byte-identical claim. STEWARD.md and the handbook do not describe the rollback
(Decision 8; re-checked: no hit for "rolled back" / "half-applied" in templates, handbook or
skills).

## Tests

- **AC1** — `transaction()` with a real `GitCli` over a temp repo: entry A modified, B staged +
  further unstaged, C untracked, D ignored; the body first checks the snapshot left the index
  file and `git status` alone (Decision 4), then rewrites A, `add -A` + commit, creates and
  stages E, raises. Asserts the full Requirement list plus the message wording. Control: the
  same body over a clean entry tree leaves HEAD at entry and the tree clean.
- **AC2** — `steward new` stamp (the REQ-087 bootstrapped shape), a tracked `src/app.py`
  modified and a new `src/helper.py`, `.git/hooks/pre-commit` exiting 1 (`core.hooksPath` pinned
  locally so a global setting cannot hide it). `steward checkpoint REQ-001 develop` exits 1 with
  the recovery line; both files byte-identical, HEAD unchanged, the step not done. Hook removed,
  re-run lands both files in the one code commit.
- **AC3** — a `GitCli` whose first `read-tree` raises (after the `reset --hard`): the error names
  the working-tree object (`git cat-file -t` says `tree`) and the command; running that command
  in a shell brings A, B, C and the index back to entry.

## Cost (Risk 2)

Measured 2026-10-25: the snapshot takes ~26 ms on this repo (550 tracked files). On FlowSteward,
the largest consumer (2 284 tracked files), a read-only `git status --untracked-files=all`, the
dominant part of the snapshot, takes ~0.17 s. Against a land that runs pytest this is noise; no
narrowing of the guarantee is needed.

## Not done here

- Whether the rollback should exist at all (Decision 2).
- A `CalledProcessError`'s captured stderr (a failing hook's output) is still not in the message;
  today's behaviour, outside this REQ.
