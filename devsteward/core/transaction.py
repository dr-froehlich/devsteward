"""The universal transaction boundary (REQ-049, REQ-047 Decision 3).

Every mutating ``steward`` command runs its body inside :func:`transaction`. It owns
**INV-3 (atomic)**: a mutation is fully applied or fully rolled back — and "rolled back" means
*back to how it was when the command started* (REQ-105). On entry it snapshots ``HEAD``, the
index and the working tree (:meth:`~devsteward.core.seams.GitTopology.snapshot`, which touches
none of them); if an untyped exception escapes the body it restores that snapshot and re-raises
as a :class:`RecoverableError` carrying the operator recovery line. So an un-enumerated edge
becomes a *clean abort + one-line recovery*, never the half-state stalemate the firefighting
loop kept producing.

The snapshot matters because a command rarely starts on a clean tree here: a develop session
leaves its whole work uncommitted for ``steward checkpoint``, and ``activate``, the backlog and
the joint verbs leave their writes uncommitted on purpose. REQ-049 restored ``HEAD`` alone
(``git reset --hard``), which reverted all of that as if it were the command's own mess and,
after the land's whole-tree stage, deleted new files too.

What is **not** rolled back: a file the command created and never staged stays in place
(visible, not mistaken for applied state), and ignored files are never touched. A
:class:`PreconditionError` (raised by ``check_invariants`` *before* the body, so nothing was
mutated) passes straight through without a rollback.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from .errors import PreconditionError, RecoverableError
from .seams import GitTopology


@contextmanager
def transaction(
    git: GitTopology, *, label: str, pass_through: tuple[type[BaseException], ...] = ()
) -> Iterator[None]:
    """Run a mutation atomically: restore the entry state if anything escapes.

    ``label`` names the command in the recovery message. Where no snapshot can be taken — a
    repo with no commit yet, an index git cannot serialize, no git at all — the rollback is
    skipped (never a reset to a state that was not saved) and the failure is still surfaced as
    a typed :class:`RecoverableError`, so no raw error reaches the caller.

    ``pass_through`` names exception types the *caller* treats as graceful refusals raised
    *before* any mutation (e.g. a lifecycle verb's "nothing to recover"): they propagate
    untouched, with **no rollback** — they mutated nothing, so there is nothing to restore.
    """
    entry = git.snapshot()
    try:
        yield
    except (PreconditionError, RecoverableError, *pass_through):
        # Already typed, or a caller-declared graceful refusal that mutated nothing — never
        # roll back or double-wrap.
        raise
    except Exception as exc:
        failed = f"{label} failed mid-mutation ({exc.__class__.__name__}: {exc})"
        if entry is None:
            raise RecoverableError(
                failed,
                recovery=(
                    "no snapshot of the state the command started from could be taken, so "
                    "nothing was rolled back — the repo is as the failure left it. Inspect "
                    "`git status` and `git log`, fix the cause above, and re-run the command."
                ),
            ) from exc
        try:
            git.restore(entry)
        except Exception as restore_exc:
            # REQ-105 Decision 5: the operator's work must never hang on a silent restore. The
            # snapshot is a set of git objects either way, so name them and the way back.
            raise RecoverableError(
                f"{failed}, and restoring the state it started from failed too "
                f"({restore_exc.__class__.__name__}: {restore_exc})",
                recovery=(
                    f"your work as it stood when the command started is saved in git — the "
                    f"working tree in object {entry.worktree_tree}, the index in object "
                    f"{entry.index_tree}, HEAD {entry.head}. Clear the cause, then get it back "
                    f"with: `{entry.recovery_command()}`"
                ),
            ) from exc
        raise RecoverableError(
            f"{failed} and was rolled back",
            recovery=(
                f"HEAD ({entry.head[:8]}), the index and the working tree — the ledger and any "
                f"uncommitted work included — are back to how they were when the command "
                f"started; a file the command created without staging it stays in place. "
                f"Inspect the cause above, fix it, and re-run the command."
            ),
        ) from exc
