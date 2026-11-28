"""REQ-108 AC4 — the served overview shows the Claude Code sessions above the needs-me strip.

Drives the real entrypoint, ``steward dashboard`` started as its own process, with a fake
``claude`` first on that process's PATH whose answer the test rewrites between requests — so
the panel's memory of when a status began (Decision 3) is the running server's, as it is for
the owner.

Resource: a loopback port and the ``dashboard`` extra in the gate interpreter. This is a
``check: live`` criterion, so a skip here is a hard red (REQ-068).
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from devsteward.config import load_config
from devsteward.core.ledger import Ledger
from devsteward.core.model import Decision

from conftest import fake_claude, write_index, write_req

pytest.importorskip("flask")  # the `dashboard` extra is a declared requirement of this gate

REPO = Path(__file__).resolve().parent.parent


def _stamp(root: Path) -> None:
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
    led = Ledger(root)
    led.park_decision(Decision(id=led.next_decision_id(), step="REQ-001:develop",
                               question="which way?", req="REQ-001"))
    led.save()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(port: int, path: str) -> tuple[int, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8")
    finally:
        conn.close()


def _rows(html: str) -> dict[str, list[str]]:
    """The sessions panel's rows, keyed by the session name, as the cells' text."""
    start = html.index("Claude Code sessions")
    panel = html[start:html.index("Needs me", start)]
    rows = {}
    for tr in re.findall(r"<tr>(.*?)</tr>", panel, re.S):
        cells = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if cells:
            rows[cells[1]] = cells + [tr]
    return rows


def test_served_overview_shows_sessions_above_needs_me(tmp_path):
    base = tmp_path / "projects"
    _stamp(base / "alpha")
    (base / "alpha" / "app").mkdir()
    inside = str((base / "alpha" / "app").resolve())
    outside = str(tmp_path / "elsewhere")

    fixture = tmp_path / "agents.json"
    calls = tmp_path / "claude-calls.log"
    fake_claude(tmp_path / "bin", f'echo "$@" >> "{calls}"\ncat "{fixture}"')

    def answer(busy_status: str, busy_reason: str | None = None) -> None:
        other = {"pid": 2, "cwd": outside, "kind": "interactive", "startedAt": 1,
                 "sessionId": "s-out", "name": "outside-1", "status": busy_status}
        if busy_reason:
            other["waitingFor"] = busy_reason
        fixture.write_text(json.dumps([
            {"pid": 1, "cwd": inside, "kind": "interactive", "startedAt": 1,
             "sessionId": "s-in", "name": "alpha-1", "status": "waiting",
             "waitingFor": "input needed"},
            other,
        ]), encoding="utf-8")

    answer("busy")
    port = _free_port()
    log = (tmp_path / "server.log").open("w")  # a file, never a pipe: a full pipe stalls the server
    proc = subprocess.Popen(
        [sys.executable, "-c", "from devsteward.cli import main; main()",
         "dashboard", "--root", str(base), "--port", str(port)],
        cwd=REPO, stdout=log, stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONPATH": str(REPO),
             "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"},
    )
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                if proc.poll() is not None or time.monotonic() > deadline:
                    pytest.fail(f"dashboard did not come up:\n{(tmp_path / 'server.log').read_text()}")
                time.sleep(0.1)

        status, html = _get(port, "/")
        assert status == 200, html[:500]
        assert '<meta http-equiv="refresh" content="60">' in html
        assert html.index("Claude Code sessions") < html.index("Needs me") < html.index("Stamped projects")
        assert "DEC-001" in html  # the needs-me strip is still there, below the panel
        rows = _rows(html)
        assert list(rows) == ["alpha-1", "outside-1"]  # waiting first, then busy
        folder, _, state, reason, duration, tr = rows["alpha-1"]
        assert (folder, state, reason, duration) == (inside, "waiting", "input needed", "≥ 0 s")
        assert 'href="/p/alpha"' in tr  # the in-project session links to its project page
        folder, _, state, reason, duration, tr = rows["outside-1"]
        assert (folder, state, reason) == (outside, "busy", "")
        assert duration.startswith("≥ ") and "href" not in tr
        assert calls.read_text().splitlines() == ["agents --json"]

        # The project page neither reloads itself nor runs `claude`.
        status, page = _get(port, "/p/alpha")
        assert status == 200 and 'http-equiv="refresh"' not in page
        assert calls.read_text().splitlines() == ["agents --json"]

        # The busy session starts waiting; the next load counts from that change, exactly.
        time.sleep(1.1)
        answer("waiting", "input needed")
        status, html = _get(port, "/")
        assert status == 200
        rows = _rows(html)
        folder, _, state, reason, duration, _tr = rows["outside-1"]
        assert (state, reason) == ("waiting", "input needed")
        assert re.fullmatch(r"\d+ s", duration), duration  # exact: no "≥"
        assert int(duration.split()[0]) < 1, duration  # counted from the change, not first sight
        assert rows["alpha-1"][4].startswith("≥ ")  # unchanged: still a lower bound
        assert int(rows["alpha-1"][4].split()[1]) >= 1  # and still counting from first sight
        assert calls.read_text().splitlines() == ["agents --json"] * 2
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        log.close()
