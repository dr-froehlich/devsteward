"""REQ-106 AC1–AC2 — the served dashboard handles one request at a time.

The incident: one press of *steward backlog-edit* wrote the edit, the browser followed the
redirect, and a second page load the owner never asked for arrived while the first was still
parsing. Both parsed REQs through one shared ``ruamel.yaml`` instance from two request threads,
both garbled, and the owner got *Internal Server Error*.

These tests drive the real entrypoint, ``steward dashboard`` started as its own process, the
way a browser does: overlapping requests and an idle connection held open throughout. A browser
opens such spare connections in advance. The idle connection keeps the fix honest: a
single-threaded server would pass the overlap and then hang on it.

Resource: a loopback port and the ``dashboard`` extra in the gate interpreter. These are
``check: live`` criteria, so a skip here is a hard red (REQ-068).
"""

from __future__ import annotations

import http.client
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import pytest
from click.testing import CliRunner

from devsteward.cli import main
from devsteward.config import load_config
from devsteward.core.ledger import Ledger

from conftest import fake_claude, write_index, write_req

pytest.importorskip("flask")  # the `dashboard` extra is a declared requirement of this gate

REPO = Path(__file__).resolve().parent.parent

#: The overview loads every project, a project page loads one. Six projects make the overview
#: about six times the project page, so the two overlap on a server that handles requests in
#: parallel, and there the project page always finishes first (AC2).
PROJECTS = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta")
N_REQS = 30

_BACKLOG = (
    "# Backlog\n\n| Handle | Need | Origin |\n|---|---|---|\n"
    "| the-need | The thing I want. | operator |\n\n"
    "## Acceptance criteria\n\n### the-need\n- It works for me.\n"
)


def _more_criteria(path: Path) -> None:
    """Give a REQ a real REQ's dozen criteria. The race lives inside the YAML parser, so the
    time a page load spends in it is what makes two loads collide."""
    extra = "".join(
        f"- id: AC{k}\n"
        f'  text: "Criterion {k}: an observable outcome, stated at the length a real one has."\n'
        f'  test: "python -m pytest tests/test_x.py::test_{k}"\n'
        "  check: regression\n"
        "  status: pending\n"
        for k in range(2, 13)
    )
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("  status: pending\n```", "  status: pending\n" + extra + "```", 1),
                    encoding="utf-8")


def _stamp(root: Path) -> None:
    root.mkdir(parents=True)
    Ledger.init(root, profile="req")
    (root / ".devsteward" / "config.yaml").write_text(
        "profile: req\nrequirements_dir: docs/requirements\n"
        "index_file: docs/requirements/REQUIREMENTS_INDEX.md\nbacklog_file: docs/BACKLOG.md\n"
        "accounts:\n  provider: single\n",
        encoding="utf-8",
    )
    cfg = load_config(root)
    rows = []
    for i in range(1, N_REQS + 1):
        rid = f"REQ-{i:03d}"
        write_req(cfg.req_dir, rid, status="done",
                  backlog_refs=["the-need"] if i == 1 else ())
        _more_criteria(cfg.req_dir / f"{rid}.md")
        rows.append((rid, f"{rid} title", "DONE", "–"))
    write_index(cfg.req_dir, rows)
    cfg.backlog_path.write_text(_BACKLOG, encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "dev"], cwd=root, check=True)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served(tmp_path: Path):
    """``steward dashboard`` over six stamped projects, as its own process; yields
    ``(root, port)``."""
    base = tmp_path / "projects"
    for name in PROJECTS:
        _stamp(base / name)
    port = _free_port()
    # The overview lists Claude Code sessions (REQ-108): an empty fake, never the real list.
    fake_claude(tmp_path / "fake-claude")
    log = (tmp_path / "server.log").open("w")  # a file, never a pipe: a full pipe stalls the server
    proc = subprocess.Popen(
        [sys.executable, "-c", "from devsteward.cli import main; main()",
         "dashboard", "--root", str(base), "--port", str(port)],
        cwd=REPO, stdout=log, stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONPATH": str(REPO),
             "PATH": f"{tmp_path / 'fake-claude'}{os.pathsep}{os.environ['PATH']}"},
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
        idle = socket.create_connection(("127.0.0.1", port))  # opened, nothing ever sent
        try:
            yield base, port
        finally:
            idle.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        log.close()


def _request(port: int, method: str, path: str, body: dict | None = None) -> tuple[int, float]:
    """One request on its own connection; returns ``(status, completion time)``. Redirects are
    not followed, so a submit answers its own 302."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        data = urlencode(body) if body is not None else None
        headers = {"Content-Type": "application/x-www-form-urlencoded"} if body is not None else {}
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        resp.read()
        return resp.status, time.monotonic()
    finally:
        conn.close()


# -- AC1 ---------------------------------------------------------------------------


def test_overlapping_requests_never_500_and_the_edit_reads_back(served):
    base, port = served
    results: list[tuple[str, int]] = []
    errors: list[BaseException] = []

    def pages():
        try:
            for _ in range(2):
                for path in ("/", "/p/alpha", "/p/beta"):
                    results.append((f"GET {path}", _request(port, "GET", path)[0]))
        except BaseException as exc:  # noqa: BLE001 — surfaced below, never swallowed
            errors.append(exc)

    edits = [(f"Reworded need number {i}.", f"First criterion {i}\r\n- Second criterion {i}\r\n")
             for i in range(1, 5)]

    def submits():
        try:
            for need, criteria in edits:
                status, _ = _request(port, "POST", "/p/alpha/backlog/the-need/edit",
                                     {"need": need, "origin": "operator", "criteria": criteria})
                results.append(("POST edit", status))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=pages) for _ in range(3)] + [threading.Thread(target=submits)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    bad = [(what, status) for what, status in results
           if status != (302 if what.startswith("POST") else 200)]
    assert not bad, f"{len(bad)} of {len(results)} responses were wrong: {bad}"
    assert len(results) == 3 * 2 * 3 + len(edits)

    old = os.getcwd()
    os.chdir(base / "alpha")
    try:
        out = CliRunner().invoke(main, ["backlog-list"]).output
    finally:
        os.chdir(old)
    assert "Reworded need number 4." in out, out
    assert "First criterion 4" in out and "Second criterion 4" in out, out


# -- AC2 ---------------------------------------------------------------------------


def test_a_request_waits_for_the_one_in_progress(served):
    _, port = served
    done: dict[str, tuple[int, float]] = {}

    overview = threading.Thread(target=lambda: done.__setitem__("/", _request(port, "GET", "/")))
    overview.start()
    time.sleep(0.15)  # the overview is being handled now; it takes well over this
    done["/p/alpha"] = _request(port, "GET", "/p/alpha")
    overview.join()

    assert done["/"][0] == 200 and done["/p/alpha"][0] == 200, done
    assert done["/p/alpha"][1] >= done["/"][1], (
        "the project page was answered while the overview was still being handled"
    )
