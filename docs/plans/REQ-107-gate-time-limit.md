# REQ-107 — A gate command's time limit is visible, declarable, and stops the whole tree

Plan for `REQ-107:develop`. Requirement: `docs/requirements/REQ-107.md` (8 decisions, four
`regression` ACs, no concept phase, no System-Test phase).

## 1. One default, one limit type (Decisions 2, 3)

`devsteward/core/model.py`

- New frozen `TimeLimit(seconds: int | float, source: str)`. `source` is opaque, human-readable
  text the profile fills (``"`timeout_seconds` on AC1"``) and the red repeats verbatim — the
  same pattern as `Step.attended_reason` / `Step.blocked_note`, so the core stays REQ-agnostic.
- `AcceptanceCheck.timeout_seconds: object = None` — the **raw** YAML value (lint judges it;
  Decision 6). `None` = absent.
- `Step.time_limits: tuple[tuple[str, TimeLimit], ...] = ()` — the declared limits of the
  step's `verify` commands, keyed by command. A command not listed runs under the default. A
  tuple of pairs, not a dict, so `Step` stays hashable.

`devsteward/core/verify.py`

- `DEFAULT_GATE_TIMEOUT = 1800` — **the** one place the value lives. No recorded rationale
  (bootstrap commit `579d8cb`); the owner kept it 2026-11-26. Read at call time, never bound
  into a default argument, so a test can lower it with `monkeypatch`.
- `valid_timeout(value) -> int | None` — a positive whole number (`int`, not `bool`), else
  `None`. Shared by lint and the profile.
- `default_limit(source=...) -> TimeLimit` and `limit_for(step, cmd) -> TimeLimit`.
- The three `1800.0` literals go: `CommandVerifier(timeout=…)`, `ReqVerifier(timeout=…)` and
  the executor's `getattr(self.verifier, "timeout", 1800.0)` are removed. Nothing passes them
  (checked: no caller, no test).

## 2. One runner that stops the whole tree (Decision 4)

`devsteward/core/verify.py::run_gate_command(cmd, *, cwd, limit, env=None) -> GateRun`

- `Popen(cmd, shell=True, start_new_session=True, stdout/stderr=PIPE, text=True)` — the gate
  command leads its own process group (REQ-025 Decision 8, as for `claude`).
- `communicate(timeout=limit.seconds)`. On `TimeoutExpired`: `os.killpg(pgid, SIGKILL)`
  (REQ-025 Decision 7's kill), `wait()`, close the pipes (never a second `communicate()`: a
  process that left the group could hold the pipe open and hang the engine).
- On any other `BaseException` while waiting (Ctrl-C → `KeyboardInterrupt`, the stop
  controller's `SystemExit(130)`): kill the group too, then re-raise. Without this the new
  session would make a Ctrl-C during `steward checkpoint` orphan the gate — the very defect
  this REQ removes.
- `GateRun(returncode, output, timed_out, elapsed)`.
- `timeout_detail(cmd, run, limit) -> str` — the one wording of a timeout red (Decision 5):
  `timed out: <cmd> — stopped after 2.0 s at its limit of 2 s, from `timeout_seconds` on AC1;
  the command and every process it started were stopped`.

All five call sites go through it:

| surface | where | limit |
|---|---|---|
| named pytest test (develop gate) | `_pytest_outcome` ← `ReqVerifier._gate_named` | `limit_for(step, cmd)` |
| non-pytest named command | `ReqVerifier._exit_code` | `limit_for(step, cmd)` |
| full suite | `ReqVerifier._gate_full_suite` | `default_limit(<full-suite source>)` |
| land re-check | `Executor._reproduces_green` (both branches; pytest via `_pytest_outcome`) | `limit_for(step, cmd)` |
| validate artifact gate | `ReqValidateRoutine._artifact_gate` → `_gate_named` | the AC's own limit |
| generic profile | `CommandVerifier.verify` | default |

`Outcome` gains `timed_out: bool = False`; a timed-out `_pytest_outcome` carries the timeout
detail in `tail`. `_gate_named` and `_reproduces_green` test `timed_out` **before**
`collected == 0`, so a timeout is never "collected 0 tests" / "collects nothing".

The full suite's default source says it has no setting of its own and that `timeout_seconds`
raises a single AC's limit only — it names the key (AC3) without promising a remedy that does
not exist (Decision 3).

## 3. The AC's limit reaches every gate (Requirement 1)

- `profiles/req/reqfile.py::_parse_acceptance` carries `timeout_seconds` raw.
- `profiles/req/verify.py::ac_limit(ac) -> TimeLimit | None` — the declared, valid limit with
  source ``"`timeout_seconds` on ACn"``; `None` when absent or invalid (lint is the guard; an
  invalid value then reads "the default" at its first red, Decision 5).
- `ac_time_limits(acs)` builds `Step.time_limits`; `ReqStepSource` sets it on the develop and
  validate steps, `ReqValidateRoutine.revalidate` on its re-run step.
- `_artifact_gate` passes `ac_limit(ac)` straight to `_gate_named(…, limit=…)` — every
  validate path (`steward validate`, `validate-record`, `steward repeat`, revalidate) runs
  through it.

## 4. Lint (Decision 6)

`devsteward/lint.py` rule 5 (active REQs, like the test-id/`check:` rules): an AC whose
`timeout_seconds` is present and not `valid_timeout` → `REQ-NNN: acceptance ACn
timeout_seconds <value> is not a positive whole number of seconds`.

## 5. The manual (Decision 8, REQ-094)

`devsteward/templates/STEWARD.md`, *Acceptance lanes*: a "time limit" bullet — default
1800 s, `timeout_seconds:` with a YAML example, that a timed-out command is stopped with
every process it started (and that a test which detaches with `setsid` owns its own cleanup),
and what the red says.

## 6. Tests — `tests/test_req107_gate_time_limit.py`

- **AC1** `test_the_acs_limit_reaches_the_develop_gate_and_the_land_recheck` — the
  bootstrapped project from `test_req087_north_star_bootstrap._bootstrapped`, REQ-001's AC
  rewritten to a sleeping test. (a) 8 s sleep, `timeout_seconds: 2` → `steward checkpoint
  REQ-001 develop` red in < 6 s, detail names the timeout, 2 s, the AC's key, elapsed ≈ 2 s.
  (b) `timeout_seconds: 30`, 3 s test → lands. (c) second project: the test returns at once
  when a gitignored `.marker` exists, else sleeps 8 s → develop gate green, land re-check (no
  marker in the extract) refused with a 2 s timeout from the AC.
- **AC2** `test_the_acs_limit_reaches_the_validate_artifact_gate` — the REQ-081 project
  shape (real git on `dev`, develop already DONE); `steward validate REQ-001` through the CLI
  with only the guided System-Tester session stubbed (`Executor.interactive_runner`). Red with
  the AC's limit; then `timeout_seconds: 30` + a 3 s test that writes into
  `DEVSTEWARD_EVIDENCE_DIR` → green.
- **AC3** `test_a_timeout_stops_the_whole_tree_and_says_timeout_on_every_gate_surface` — a
  `tree.py` helper (child → grandchild, both write their PID and sleep 60 s), driven by each
  surface: develop named pytest, non-pytest named command, full suite (default lowered to 2 s
  via `monkeypatch` of `DEFAULT_GATE_TIMEOUT`), land re-check (`Executor._capture_gap` on a
  real repo), validate artifact gate (`_artifact_gate`). Two seconds after each red neither PID
  runs (zombies count as dead); the detail says "timed out", the limit, source and elapsed,
  never "collected 0 tests"/"collects nothing", and names `timeout_seconds` for the default.
  Survivors are killed in a `finally`, so a red run leaks nothing.
- **AC4** `test_lint_refuses_a_timeout_that_is_not_a_positive_whole_number` — one problem
  each for `0`, `-5`, `1.5`, `"2h"`, `true`, naming REQ and AC; `8100` and absent are clean.

## Files touched

`devsteward/core/model.py`, `devsteward/core/verify.py`, `devsteward/core/executor.py`,
`devsteward/profiles/req/{reqfile,source,verify,validate}.py`, `devsteward/lint.py`,
`devsteward/templates/STEWARD.md`, `tests/test_req107_gate_time_limit.py`, this plan.
