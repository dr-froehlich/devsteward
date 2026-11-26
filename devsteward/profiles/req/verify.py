"""REQ-015 + REQ-028 + REQ-029 — the REQ profile's verifier: give the gate real teeth.

The generic :class:`~devsteward.core.verify.CommandVerifier` marker-trusts any step that
declares no tests. For the REQ workflow that is exactly the false-done hole: a delivering
step that carried no per-phase tests auto-passed, and a REQ that declared no acceptance
tests at all reached ``done`` without the engine ever running anything (an empty no-op once
landed this way).

After REQ-029 the REQ profile has one step per REQ — ``develop`` — and it is the delivering
gate: it carries the acceptance ``test:`` commands and the engine lands the REQ mechanically
only when it runs green. REQ-015 made *exit-0 ⇒ green*; REQ-028 sharpens what "green" means,
because exit-0 lies in four ways:

* **a skip exits 0** — a ``pytest.skip`` lands as a pass, so a "prove X" test that declines
  to run is indistinguishable from one that proved X. A named test that **skips** now fails
  the gate (skip ≠ green); skip stays legal in the *full suite*, just not load-bearing.
* **a typo'd / renamed / unowned test id collects nothing** — an empty selection read as
  green. A named test that **collects zero tests** now fails the gate.
* **the per-AC gate never runs the rest of the suite** — a known-broken behaviour could
  ship green. At land the engine now also runs the **full project suite** and requires it
  clean (suite skips stay legal).
* **the verifier shelled into a context without the venv** — ``127 pytest: not found`` read
  as "not yet verified". The land gate resolves the **project's configured environment**
  first; an unusable one is a hard, surfaced error (see :class:`NoUsableEnvError`).

Any non-``develop`` step (a generic or phase-less step) still passes on marker-trust
(REQ-015 Decision 2) — the sharpened semantics gate the delivering ``develop`` step.
"""

from __future__ import annotations

import shlex

from ...core.model import AcceptanceCheck, Step, TimeLimit
from ...core.verify import (
    CommandVerifier,
    NoUsableEnvError,
    _is_pytest_command,
    _pytest_outcome,
    _rebind_interpreter,
    default_limit,
    limit_for,
    resolve_test_interpreter,
    run_gate_command,
    timeout_detail,
    valid_timeout,
)

#: The full suite is not an acceptance criterion and has no limit setting of its own
#: (REQ-107 Decisions 1/3): its red names the key without promising it a remedy it lacks.
FULL_SUITE_LIMIT_SOURCE = (
    "the default — the full suite has no limit setting of its own; `timeout_seconds` "
    "raises the limit of a single acceptance criterion only"
)


def ac_limit(ac: AcceptanceCheck) -> TimeLimit | None:
    """The criterion's own declared limit (REQ-107), or ``None`` when it declares none.

    An invalid ``timeout_seconds`` is ``None`` here too — ``steward lint`` is its guard
    (Decision 6), and a red under it reads "the default", which exposes the bad key."""
    seconds = valid_timeout(ac.timeout_seconds)
    if seconds is None:
        return None
    return TimeLimit(seconds, f"`timeout_seconds` on {ac.id or 'its criterion'}")


def ac_time_limits(acs) -> tuple[tuple[str, TimeLimit], ...]:
    """``Step.time_limits`` for the commands of ``acs`` — only the declared ones."""
    pairs: list[tuple[str, TimeLimit]] = []
    for ac in acs:
        limit = ac_limit(ac)
        if limit is not None and ac.test:
            pairs.append((ac.test, limit))
    return tuple(pairs)


class ReqVerifier:
    """The develop gate: a REQ's named behaviour must observably run and pass.

    ``full_suite`` is the command for the project's whole test suite (AC3); ``None`` (the
    bare-constructor default) disables that gate so unit checks can isolate the named-test
    semantics — :func:`devsteward.build.build_verifier` threads the configured default
    (``python -m pytest``) for real runs. ``python`` is the optional configured interpreter
    (``verify.python``) the gate resolves the suite under (AC4).

    ``exclude_nodeids`` (REQ-068 Decision 2) is the project-wide set of one-time
    ``artifact``/``manual`` acceptance node-ids — they are **deselected** from the full-suite
    run so a one-time validation of an already-done REQ never gates a later REQ's develop.
    The develop gate is deterministic: it runs this REQ's ``regression`` + ``live`` lane tests
    as named tests (a skip is a hard red, REQ-028) and the hermetic suite, and a hand-edited
    marker expression never decides lane membership.
    """

    def __init__(
        self,
        cwd: str | None = None,
        full_suite: str | None = None,
        python: str | None = None,
        exclude_nodeids: tuple[str, ...] = (),
    ):
        self.cwd = cwd
        self.full_suite = full_suite
        self.python = python
        self.exclude_nodeids = tuple(exclude_nodeids)
        self._inner = CommandVerifier(cwd=cwd)

    def verify(self, step: Step) -> tuple[bool, str]:
        # Non-delivering steps (none in the REQ profile after REQ-029, but a generic/phase-
        # less step may reach here) → marker-trust via the inner verifier; the guarantee is
        # enforced on the delivering ``develop`` gate.
        if step.phase != "develop":
            return self._inner.verify(step)

        if not step.verify and step.lands:
            return (
                False,
                "develop step has no acceptance tests — a REQ cannot land on marker-trust; "
                "declare at least one runnable acceptance criterion the engine re-runs",
            )
        # A develop step with no named regression tests but a trailing validate step
        # (``lands=False``, REQ-030) is not marker-trust: the REQ's runnable gate lives at
        # validation (the decoupled artifact/manual oracle). The full suite still runs.

        # AC4 — resolve the project's configured test environment before running anything;
        # an unusable env is a hard, surfaced error, never a silent pass-ahead to a 127.
        try:
            interpreter = resolve_test_interpreter(self.cwd, self.python)
        except NoUsableEnvError as exc:
            return False, f"no usable test environment: {exc}"

        details: list[str] = []
        for cmd in step.verify:
            ok, detail = self._gate_named(cmd, interpreter, limit=limit_for(step, cmd))
            details.append(detail)
            if not ok:
                return False, "\n".join(details)

        # AC3 — every named AC test passed; the rest of the suite must also be clean.
        ok, detail = self._gate_full_suite(interpreter)
        if detail:
            details.append(detail)
        if not ok:
            return False, "\n".join(details)
        return True, "\n".join(details)

    def _gate_named(
        self,
        cmd: str,
        interpreter: str,
        env: dict[str, str] | None = None,
        limit: TimeLimit | None = None,
    ) -> tuple[bool, str]:
        """A named acceptance test passes only if it collected and every test *passed*.

        AC1: a skip fails. AC2: zero collected fails. A non-pytest command (no per-test
        signal) falls back to exit-code semantics. ``env`` overlays the child environment
        (REQ-075 AC3: an ``artifact`` grading command receives ``DEVSTEWARD_EVIDENCE_DIR``).
        ``limit`` is the criterion's time limit (REQ-107); ``None`` runs under the default. A
        timeout is decided **before** zero collection — it is reported as a timeout.
        """
        limit = limit or default_limit()
        resolved = _rebind_interpreter(cmd, interpreter)
        if not _is_pytest_command(resolved):
            return self._exit_code(cmd, resolved, env=env, limit=limit)
        o = _pytest_outcome(resolved, self.cwd, limit, env=env, label=cmd)
        if o.timed_out:
            return False, f"[timeout] {cmd}\n    {o.tail}"
        head = f"[{o.returncode}] {cmd}"
        if o.collected == 0:
            return (
                False,
                f"{head}\n    collected 0 tests — non-existent, renamed, or unowned "
                f"test id\n    {o.tail}",
            )
        if o.skipped:
            return (
                False,
                f"{head}\n    {o.skipped} skipped of {o.collected} — a skip cannot satisfy "
                f"a land gate (skip ≠ green)\n    {o.tail}",
            )
        if o.failed or o.errors:
            return (
                False,
                f"{head}\n    {o.failed} failed, {o.errors} errors of {o.collected}"
                f"\n    {o.tail}",
            )
        return True, f"{head}\n    {o.passed} passed"

    def _gate_full_suite(self, interpreter: str) -> tuple[bool, str]:
        """Run the whole project suite; any failure/error fails the land (skips stay legal).

        REQ-068 Decision 2: a one-time ``artifact``/``manual`` validation never gates a later
        REQ's develop — every such node-id (project-wide) is **deselected** from the suite.
        The deselection is pytest-specific (``--deselect``); a non-pytest full suite keeps
        exit-code semantics, untouched (tech-agnostic, like the rest of the gate).
        """
        if not self.full_suite:
            return True, ""
        resolved = _rebind_interpreter(self.full_suite, interpreter)
        if self.exclude_nodeids and _is_pytest_command(resolved):
            resolved += "".join(
                f" --deselect {shlex.quote(nid)}" for nid in self.exclude_nodeids
            )
        limit = default_limit(FULL_SUITE_LIMIT_SOURCE)
        proc = run_gate_command(resolved, cwd=self.cwd, limit=limit)
        if proc.timed_out:
            label = f"full suite ({self.full_suite})"
            return False, f"[timeout] {label}\n    {timeout_detail(label, proc, limit)}"
        if proc.returncode != 0:
            tail = "\n    ".join(proc.output.strip().splitlines()[-3:])
            return (
                False,
                f"[{proc.returncode}] full suite ({self.full_suite}) — suite not clean"
                f"\n    {tail}",
            )
        return True, f"[0] full suite clean ({self.full_suite})"

    def _exit_code(
        self,
        cmd: str,
        resolved: str,
        env: dict[str, str] | None = None,
        limit: TimeLimit | None = None,
    ) -> tuple[bool, str]:
        """Exit-code fallback for a non-pytest named command (no per-test outcomes).

        ``env`` overlays the child environment (REQ-075 AC3); ``limit`` is its time limit
        (REQ-107), the default when ``None``."""
        limit = limit or default_limit()
        proc = run_gate_command(resolved, cwd=self.cwd, limit=limit, env=env)
        if proc.timed_out:
            return False, f"[timeout] {cmd}\n    {timeout_detail(cmd, proc, limit)}"
        tail = "\n    ".join(proc.output.strip().splitlines()[-3:])
        detail = (
            f"[{proc.returncode}] {cmd} "
            f"(not a pytest command — per-test outcomes unavailable)\n    {tail}"
        )
        return proc.returncode == 0, detail
