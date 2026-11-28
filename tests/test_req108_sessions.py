"""REQ-108 AC1–AC3 — the Claude Code sessions panel on the dashboard's overview.

What these tests defend: the panel reads ``claude agents --json`` and nothing else, shows what
it returns truthfully (Claude Code's own words, an honest "≥" where the dashboard did not see a
status begin), and a list it cannot read costs the panel one error line, never the page.

Every test drives a fake ``claude`` first on PATH; none needs a real Claude Code session.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest

from devsteward.config import load_config
from devsteward.core.ledger import Ledger
from devsteward.core.model import Decision
from devsteward.dashboard import sessions
from devsteward.dashboard.sessions import Seen, Tracker, format_duration, read_panel

from conftest import fake_claude, write_index, write_req


def _stamp(root: Path, *, parked: bool = False) -> None:
    root.mkdir(parents=True)
    Ledger.init(root, profile="req")
    (root / ".devsteward" / "config.yaml").write_text(
        "profile: req\nrequirements_dir: docs/requirements\n"
        "index_file: docs/requirements/REQUIREMENTS_INDEX.md\naccounts:\n  provider: single\n",
        encoding="utf-8",
    )
    cfg = load_config(root)
    write_req(cfg.req_dir, "REQ-001", status="open")
    write_index(cfg.req_dir, [("REQ-001", "one", "OPEN", "–")])
    if parked:
        led = Ledger(root)
        led.park_decision(Decision(id=led.next_decision_id(), step="REQ-001:develop",
                                   question="which way?", req="REQ-001"))
        led.save()


def _listing(bin_dir: Path, fixture: Path, log: Path | None = None, fail_flag: Path | None = None):
    """A fake ``claude`` that prints ``fixture``; it logs its argv to ``log`` and exits 1 while
    ``fail_flag`` exists."""
    lines = []
    if log is not None:
        lines.append(f'echo "$@" >> "{log}"')
    if fail_flag is not None:
        lines.append(f'if [ -e "{fail_flag}" ]; then echo "listing broke" >&2; exit 1; fi')
    lines.append(f'cat "{fixture}"')
    return fake_claude(bin_dir, "\n".join(lines))


def _el(sid: str, cwd: str, status: str, waiting_for: str | None = None, **extra) -> dict:
    e = {"pid": 4242, "cwd": cwd, "kind": "interactive", "startedAt": 1795840763276,
         "sessionId": sid, "name": f"name-{sid}", "status": status}
    if waiting_for is not None:
        e["waitingFor"] = waiting_for
    return e | extra


# -- AC1 ---------------------------------------------------------------------------


def test_sessions_are_read_from_claude_agents_json_only(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    _stamp(root / "alpha")
    (root / "alpha" / "src" / "deep").mkdir(parents=True)
    (root / "plain").mkdir()  # under the root, not stamped: no link
    # A stamped project whose folder under the root is a symlink to elsewhere, as on the
    # owner's box (live proof): a session may name it by either path.
    _stamp(tmp_path / "mnt" / "linked")
    (root / "linked").symlink_to(tmp_path / "mnt" / "linked")
    home = tmp_path / "home"

    fixture = tmp_path / "agents.json"
    fixture.write_text(json.dumps([
        _el("s-busy", str(root / "alpha" / "src" / "deep"), "busy"),
        _el("s-odd", "/opt/elsewhere", "compacting"),  # a status the code does not know
        _el("s-wait-out", str(home / "work" / "outside"), "waiting", "input needed"),
        _el("s-idle", str(root / "plain"), "idle"),
        _el("s-wait-in", str(root / "alpha"), "waiting", "dialog open"),
        _el("s-link", str(root / "linked"), "idle"),  # by the symlink
        _el("s-real", str(tmp_path / "mnt" / "linked"), "idle"),  # by the real path
    ]), encoding="utf-8")
    log = tmp_path / "argv.log"
    _listing(tmp_path / "bin", fixture, log)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")

    stamped = {"alpha": root / "alpha", "linked": root / "linked"}
    panel = read_panel(Tracker(), stamped, home=home, now=1000.0)

    assert panel.error == ""
    got = [(r.session_id, r.folder, r.project, r.status, r.waiting_for) for r in panel.rows]
    assert got == [
        # waiting first, by folder ("/…" sorts before "~/…")
        ("s-wait-in", str(root / "alpha"), "alpha", "waiting", "dialog open"),
        ("s-wait-out", "~/work/outside", None, "waiting", "input needed"),
        ("s-real", str(tmp_path / "mnt" / "linked"), "linked", "idle", None),
        ("s-link", str(root / "linked"), "linked", "idle", None),
        ("s-idle", str(root / "plain"), None, "idle", None),
        ("s-busy", str(root / "alpha" / "src" / "deep"), "alpha", "busy", None),
        ("s-odd", "/opt/elsewhere", None, "compacting", None),  # shown as it comes, last
    ]
    assert [r.name for r in panel.rows][0] == "name-s-wait-in"
    assert all(r.duration == "≥ 0 s" for r in panel.rows)  # all first seen just now
    assert sessions.tilde(str(home), home) == "~"

    # Exactly one `claude` invocation, and it was `claude agents --json`.
    assert log.read_text(encoding="utf-8").splitlines() == ["agents --json"]


# -- AC2 ---------------------------------------------------------------------------


def _shown(seen: Seen, now: float) -> str:
    return format_duration(now - seen.since, seen.exact)


def test_time_in_status_counts_from_the_observed_change(tmp_path, monkeypatch):
    a_busy = _el("a", "/x", "busy")
    a_wait = _el("a", "/x", "waiting", "input needed")
    b_wait = _el("b", "/y", "waiting", "input needed")
    b_dialog = _el("b", "/y", "waiting", "dialog open")

    t = Tracker()
    # First sight: a lower bound counted from that first sight.
    s = t.observe([a_busy, b_wait], 1000)
    assert s["a"] == Seen(("busy", None), 1000, exact=False)
    assert _shown(s["a"], 1000) == "≥ 0 s"
    # The same pair read again keeps counting from the first sight and stays a lower bound.
    s = t.observe([a_busy, b_wait], 1045)
    assert s["a"] == Seen(("busy", None), 1000, exact=False)
    assert _shown(s["a"], 1045) == "≥ 45 s"
    # A status change, and a `waitingFor` change alone, observed at t2: exact, from t2.
    s = t.observe([a_wait, b_dialog], 1100)
    assert s["a"] == Seen(("waiting", "input needed"), 1100, exact=True)
    assert s["b"] == Seen(("waiting", "dialog open"), 1100, exact=True)
    s = t.observe([a_wait, b_dialog], 1145)
    assert _shown(s["a"], 1145) == "45 s" and _shown(s["b"], 1145) == "45 s"
    # A session that leaves the list and returns starts again as a lower bound.
    s = t.observe([b_dialog], 1200)
    assert "a" not in s
    s = t.observe([a_wait, b_dialog], 1260)
    assert s["a"] == Seen(("waiting", "input needed"), 1260, exact=False)
    for now in (1380, 1500, 1530):
        s = t.observe([a_wait, b_dialog], now)
    assert _shown(s["a"], 1530) == "≥ 4 min"
    # Read a refresh apart for an hour: the exact count keeps going.
    now = 1530
    while now < 1100 + 3900:
        now = min(now + 60, 1100 + 3900)
        s = t.observe([a_wait, b_dialog], now)
    assert _shown(s["b"], now) == "1 h 05 min"

    # The gap rule: exactly 120 s after the last read is still continuous ...
    s = t.observe([a_wait, b_dialog], now + 120)
    assert s["b"].since == 1100 and s["b"].exact
    last = now + 120
    # ... more than 120 s forgets everything first — even a changed pair is a lower bound.
    s = t.observe([a_busy, b_dialog], last + 121)
    assert s["a"] == Seen(("busy", None), last + 121, exact=False)
    assert s["b"] == Seen(("waiting", "dialog open"), last + 121, exact=False)

    # A failed read is not a read: through the real reader, with a fake that can break.
    fixture = tmp_path / "agents.json"
    flag = tmp_path / "fail"
    _listing(tmp_path / "bin", fixture, fail_flag=flag)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")

    def read(now: float, *elements: dict, fail: bool = False):
        fixture.write_text(json.dumps(list(elements)), encoding="utf-8")
        flag.touch() if fail else flag.unlink(missing_ok=True)
        return read_panel(tracker, {}, now=now, home=tmp_path)

    tracker = Tracker()
    read(5000, a_busy)
    assert read(5060, a_wait).rows[0].duration == "0 s"  # the change, seen exact
    broken = read(5100, a_wait, fail=True)
    assert broken.rows == [] and "listing broke" in broken.error
    # A good read 110 s after the last good one: the failed read in between changed nothing.
    row = read(5170, a_wait).rows[0]
    assert (row.since, row.exact, row.duration) == (5060, True, "1 min")
    # Failed reads do not keep the memory alive: 130 s after the last good read, all reset.
    read(5250, a_wait, fail=True)
    row = read(5300, a_wait).rows[0]
    assert (row.since, row.exact, row.duration) == (5300, False, "≥ 0 s")


# -- AC3 ---------------------------------------------------------------------------


def _section(html: str) -> str:
    start = html.index("Claude Code sessions")
    return html[start:html.index("Needs me", start)]


def _gone_or_zombie(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] == "Z"


def test_an_unreadable_session_list_shrinks_to_an_error_line(tmp_path, monkeypatch):
    pytest.importorskip("flask")  # the `dashboard` extra is a declared requirement of this gate
    from devsteward.dashboard.app import create_app

    root = tmp_path / "projects"
    _stamp(root / "alpha", parked=True)
    app = create_app(root)
    app.config["TESTING"] = True
    client = app.test_client()

    # PATH holds git (the overview reads git facts) and, per case, one fake `claude`.
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "git").symlink_to(shutil.which("git"))
    pidfile = tmp_path / "sleeper.pid"
    cases = {
        "missing": (None, "no `claude` on PATH"),
        "exit": ('echo "agents: not today" >&2\nexit 3',
                 "`claude agents --json` exited 3: agents: not today"),
        "text": ("echo 'Sessions: none'", "`claude agents --json` printed text that is not JSON"),
        "no-cwd": ("""echo '[{"sessionId": "s1", "status": "busy"}]'""",
                   "`claude agents --json`: element 1 of 1 has no `cwd`"),
        "silent": (f'"{shutil.which("sleep")}" 30 &\necho $! > "{pidfile}"\nwait',
                   "`claude agents --json` did not answer within 0.5 s"),
    }
    for case, (body, cause) in cases.items():
        bin_dir = tmp_path / f"bin-{case}"
        bin_dir.mkdir()
        if body is not None:
            fake_claude(bin_dir, body)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{tools}")
        app.config["SESSIONS_TIMEOUT"] = 0.5 if case == "silent" else sessions.TIMEOUT_SECONDS

        started = time.monotonic()
        resp = client.get("/")
        elapsed = time.monotonic() - started
        html = resp.get_data(as_text=True)

        assert resp.status_code == 200, (case, html[:400])
        panel = _section(html)
        assert panel.count('class="err"') == 1, (case, panel)
        assert f"Cannot list the sessions: {cause}" in panel, (case, panel)
        assert "<table>" not in panel and "No Claude Code session is running" not in panel, case
        # The rest of the overview renders: the needs-me strip with the parked decision ...
        needs = html[html.index("Needs me"):html.index("Stamped projects")]
        assert "DEC-001" in needs and "which way?" in needs, (case, needs)
        # ... and the project list.
        assert 'href="/p/alpha"><strong>alpha</strong>' in html, case

        if case == "silent":
            assert elapsed < 5, f"the timed-out read held the page for {elapsed:.1f} s"
            pid = int(pidfile.read_text())
            deadline = time.monotonic() + 3
            while not _gone_or_zombie(pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert _gone_or_zombie(pid), "the timed-out `claude` left a process running"

    # And with the list readable again, the panel is back.
    fake_claude(tmp_path / "bin-ok", "echo '[]'")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin-ok'}{os.pathsep}{tools}")
    html = client.get("/").get_data(as_text=True)
    assert "No Claude Code session is running." in _section(html)
    assert re.search(r"Claude Code sessions <span class=\"badge\">0</span>", html)
