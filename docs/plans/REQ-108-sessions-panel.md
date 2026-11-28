# REQ-108 — Claude Code sessions on the dashboard

Plan for `REQ-108:develop`. Requirement: `docs/requirements/REQ-108.md` (10 decisions, three
`regression` ACs and one `live` AC, no concept phase, no System-Test phase). Decision 3 gained
the 120 s gap rule at develop (owner's call, 2026-11-28).

## 1. The reader — `devsteward/dashboard/sessions.py` (new, no Flask)

Pure reads beside `model.py`, so the tests drive it without a web framework.

- `COMMAND = ("claude", "agents", "--json")` — the one `claude` command the dashboard runs
  (Decision 2). `TIMEOUT_SECONDS = 10.0` (Decision 8). `MAX_GAP_SECONDS = 120.0` (Decision 3).
- `read_agents(timeout) -> list[dict]` — `Popen(COMMAND, start_new_session=True,
  stdin=DEVNULL)`, `communicate(timeout)`. On timeout the whole group is killed with REQ-107's
  `core.verify._kill_group` (never a second `communicate()`). Raises `SessionsUnreadable` with
  the cause in words: no `claude` on PATH; did not answer within N s; exited N (+ first stderr
  line); printed text that is not JSON; JSON that is not an array; element *i* of *n* is not
  an object / has no `sessionId` | `cwd` | `status` (a missing, empty or non-string value).
- `Tracker` — Decision 3's memory, one per app (the process). Per `sessionId`: the pair
  `(status, waitingFor)`, `since`, `exact`. `observe(agents, now)`:
  1. if there was no previous successful read, or `now - last_read > max_gap` → forget all;
  2. new id → `since=now, exact=False`; same pair → kept; changed pair → `since=now,
     exact=True`; ids not in the list are dropped;
  3. `last_read = now`.
  A failed read never calls `observe`, so it is not a read: one failed reload changes
  nothing, a long error spell resets through the gap. Wall clock (`time.time()`), so a host
  suspend counts as a gap.
- `format_duration(seconds, exact)` → `45 s` / `4 min` / `1 h 05 min`, prefixed `≥ ` when not
  exact.
- `SessionRow` (session_id, cwd, folder, name, status, waiting_for, project, since, exact,
  now; `.duration`), `SessionsPanel(rows, error)`.
- `read_panel(tracker, stamped, *, timeout, now=None, home=None)` — `stamped` maps each
  stamped project's name to its folder under the root. Reads, observes, builds rows: `folder`
  = cwd with the home directory as `~`; `project` = the stamped project whose folder (as
  scanned or resolved) contains the cwd (as given or resolved) — a project folder may be a
  symlink, found in the live proof —, else `None`; `waiting_for` verbatim (`None` when
  absent/empty). Order: waiting, idle, busy, then
  any other status; then status, then folder. An unreadable list → `SessionsPanel([], cause)`
  and the tracker is untouched.

## 2. The app — `devsteward/dashboard/app.py`

- `create_app` builds one `Tracker` and sets `app.config["SESSIONS_TIMEOUT"] =
  TIMEOUT_SECONDS` (the injection point AC3 uses). Requests are already serialized by
  REQ-106's lock, so the tracker needs no lock of its own.
- `overview()` maps the stamped projects to their folders from the same `_refs()` scan and passes
  `sessions=read_panel(...)` to the template. `project()`, `req_page()` and every POST are
  unchanged: no `claude` there.

## 3. Templates

- `base.html`: an empty `{% block head %}` inside `<head>`, plus status colours
  (`.st-waiting` warn/bold, `.st-busy` info, `.st-idle` muted).
- `overview.html`: `{% block head %}<meta http-equiv="refresh" content="60">` (Decision 5, no
  JavaScript); a **Claude Code sessions** section before *Needs me*: a table (Folder — linked
  to `/p/<name>` when inside a stamped project —, Name, Status, Waiting for, In status), or one
  muted line when none runs, or one error line naming the cause. English only, in the template.

## 4. Manual and docs (Decision 10, REQ-094)

- `devsteward/templates/STEWARD.md`, the `steward dashboard` row: names the sessions panel,
  that it reads `claude agents --json` (the one `claude` command it runs; it never starts a
  session) and that the overview reloads every 60 s.
- `steward dashboard --help` docstring, the package/app docstrings, and the handbook's
  dashboard paragraph (`devsteward/handbook/_01-format.qmd`) say the same.

## 5. Tests

- `tests/conftest.py`: `fake_claude(bin_dir, script_body)` writes an executable `claude` shim;
  shared by the new and the hermeticized tests.
- `tests/test_req108_sessions.py`
  - **AC1** `test_sessions_are_read_from_claude_agents_json_only` — fake on PATH logging argv
    and printing a fixture (waiting with `waitingFor`, idle, busy, one cwd in a subfolder of a
    stamped project, one under the injected home outside the root, one unknown status).
    Asserts rows, folder (`~/…`), project link, verbatim status/reason, order, and exactly one
    invocation `agents --json`.
  - **AC2** `test_time_in_status_counts_from_the_observed_change` — `Tracker` with an injected
    clock: first sight lower bound; same pair keeps counting; a status change and a
    `waitingFor`-only change are exact from t2; leave-and-return is a lower bound; a read
    > 120 s after the last good one resets (even a changed pair is a lower bound); a failed
    `read_panel` in between, then a good read within 120 s, changes nothing. Renders `45 s`,
    `≥ 4 min`, `1 h 05 min`.
  - **AC3** `test_an_unreadable_session_list_shrinks_to_an_error_line` — Flask test client
    over a stamped project with a parked decision; for each cause (no `claude` on PATH, exit
    non-zero, not JSON, element without `cwd`, no answer within an injected 0.5 s): 200, one
    error line naming the cause, the parked decision in *Needs me*, the project listed. The
    timeout case also proves the fake's child process was killed.
- `tests/test_req108_served_sessions.py`
  - **AC4** `test_served_overview_shows_sessions_above_needs_me` (`live`) — `steward
    dashboard` as its own process, fake `claude` first on PATH reading a fixture file: panel
    before *Needs me*, rows with folder/status/reason/duration, the in-project row links to
    `/p/alpha`, the 60 s refresh declared on `/` and absent on `/p/alpha`, one `claude` call
    per overview and none for the project page; then the fixture flips busy → waiting and a
    second GET shows it waiting, exact (no `≥`).
- Hermetic overview loads elsewhere: the `client` fixture in `tests/test_dashboard.py`,
  `tests/test_req102_joint_only.py` and the served fixture in
  `tests/test_req106_served_dashboard.py` put a fake `claude` printing `[]` first on PATH, so
  the gate never runs the owner's real `claude agents --json`.

## 6. Live proof (attended, Requirement *The live proof*)

Bring `steward dashboard` up on this box with the owner, compare the panel with `claude agents
--json` while sessions run — one waiting on an ask/interview question and one on a permission
prompt — record the `waitingFor` texts and the observed reload interval in the REQ's Notes,
fix what the real output turns up.
