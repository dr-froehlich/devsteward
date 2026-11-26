"""REQ-107 — a gate command's time limit is visible and declarable, a timeout stops the whole
process tree, and a timeout is reported as a timeout.

Before REQ-107 every gate command ran under one undocumented 30-minute limit, a timeout
killed only the process the engine started (the rest of the tree ran on, reparented to init),
and a timed-out pytest command was reported as "collected 0 tests". An acceptance criterion
may now carry ``timeout_seconds``; every gate command runs in a process group of its own that
a timeout kills whole; and the red says it timed out, after how long, at which limit, and
where that limit came from.

Local processes only — a test that sleeps and a test that starts a child — so nothing here
skips.

* **AC1** ``test_the_acs_limit_reaches_the_develop_gate_and_the_land_recheck``
* **AC2** ``test_the_acs_limit_reaches_the_validate_artifact_gate``
* **AC3** ``test_a_timeout_stops_the_whole_tree_and_says_timeout_on_every_gate_surface``
* **AC4** ``test_lint_refuses_a_timeout_that_is_not_a_positive_whole_number``
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from devsteward import cli as cli_mod
from devsteward.build import build_executor
from devsteward.cli import main
from devsteward.config import load_config
from devsteward.core import verify as core_verify
from devsteward.core.ledger import Ledger
from devsteward.core.model import Step, StepStatus
from devsteward.lint import lint
from devsteward.profiles.req import ReqStepSource
from devsteward.profiles.req.reqfile import parse_req
from devsteward.profiles.req.validate import ReqValidateRoutine
from devsteward.profiles.req.verify import ReqVerifier

from conftest import write_index
from test_req087_north_star_bootstrap import _bootstrapped

_CONFIG = """\
profile: req
accounts:
  provider: single
git:
  production_branch: main
  integration_branch: dev
"""

_FROM_AC1 = "limit of 2 s, from `timeout_seconds` on AC1"
_ELAPSED = re.compile(r"stopped after (\d+\.\d) s")


@pytest.fixture(autouse=True)
def _plain_shell(monkeypatch):
    """`steward validate` refuses inside a Claude session; the suite itself may run in one."""
    monkeypatch.delenv("CLAUDECODE", raising=False)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout


def _elapsed(detail: str) -> float:
    m = _ELAPSED.search(detail)
    assert m, f"the red names no elapsed seconds:\n{detail}"
    return float(m.group(1))


def _sleep_test(seconds: float, *, evidence: bool = False) -> str:
    """A pytest test that sleeps ``seconds``; with ``evidence`` it then writes a file into
    the evidence dir the engine hands an artifact grading command."""
    body = f"    time.sleep({seconds})\n"
    if evidence:
        body += (
            '    Path(os.environ["DEVSTEWARD_EVIDENCE_DIR"], "proof.txt")'
            '.write_text("observed\\n")\n'
        )
    return (
        "import os\nimport time\nfrom pathlib import Path\n\n\n"
        "def test_slow():\n" + body
    )


def _acceptance(acs) -> str:
    """A ``yaml acceptance`` block; each AC is (id, test, check, timeout_seconds | None)."""
    out = ["```yaml acceptance"]
    for ac_id, test, check, timeout in acs:
        out += [
            f"- id: {ac_id}",
            f"  text: {ac_id} holds.",
            f'  test: "{test}"',
            f"  check: {check}",
        ]
        if timeout is not None:
            out.append(f"  timeout_seconds: {timeout}")
        out.append("  status: pending")
    out.append("```")
    return "\n".join(out)


def _req_text(rid: str, acs) -> str:
    return (
        f"---\nid: {rid}\ntitle: \"{rid} title\"\nstatus: open\nkind: feature\n"
        f"added: 2026-11-26\ncompleted: null\nverified_by: null\ndepends_on: []\n"
        f"concept_refs: []\nscenario_refs: []\nsupersedes: null\ntags: []\n---\n\n"
        f"## Context\n\n{rid} context.\n\n## Requirement\n\nDo the thing.\n\n"
        + _acceptance(acs) + "\n\n## Notes\n\nNone.\n"
    )


def _set_req001_ac(project: Path, test: str, timeout: int) -> None:
    """Rewrite the stamped REQ-001's acceptance block to one regression AC."""
    path = project / "docs" / "requirements" / "REQ-001.md"
    block = _acceptance([("AC1", test, "regression", timeout)])
    text = re.sub(
        r"```yaml acceptance\n.*?```", lambda _m: block, path.read_text(encoding="utf-8"),
        count=1, flags=re.S,
    )
    path.write_text(text, encoding="utf-8")


# -- AC1: the develop gate and the land re-check --------------------------------


def test_the_acs_limit_reaches_the_develop_gate_and_the_land_recheck(tmp_path, monkeypatch):
    """AC1, through `steward checkpoint`: the AC's `timeout_seconds` is the limit of the
    develop gate (red in ~2 s, named as a timeout from that AC), raising it lands the same
    proof, and the land re-check runs under the AC's limit too, not the default."""
    project = _bootstrapped(tmp_path, "slow")
    slow = project / "tests" / "test_slow.py"
    cmd = "python -m pytest tests/test_slow.py::test_slow"

    # (a) an 8 s proof under a 2 s limit: red, quickly, and named as a timeout.
    slow.write_text(_sleep_test(8), encoding="utf-8")
    _set_req001_ac(project, cmd, 2)
    monkeypatch.chdir(project)
    started = time.monotonic()
    red = CliRunner().invoke(main, ["checkpoint", "REQ-001", "develop"])
    took = time.monotonic() - started
    assert red.exit_code != 0, red.output
    assert took < 6, f"the red took {took:.1f} s — the AC's 2 s limit did not apply"
    assert "timed out" in red.output, red.output
    assert _FROM_AC1 in red.output, red.output
    assert 1.5 <= _elapsed(red.output) < 4, red.output
    assert "collected 0 tests" not in red.output
    assert Ledger(project).status_of("REQ-001:develop") is not StepStatus.DONE

    # (b) only that AC changed: a 3 s proof under a 30 s limit lands green.
    slow.write_text(_sleep_test(3), encoding="utf-8")
    _set_req001_ac(project, cmd, 30)
    green = CliRunner().invoke(main, ["checkpoint", "REQ-001", "develop"])
    assert green.exit_code == 0, green.output
    assert Ledger(project).status_of("REQ-001:develop") is StepStatus.DONE

    # (c) a proof that is instant in the working tree (a gitignored marker) and slow in the
    #     clean extract: it passes the develop gate, and the land re-check stops it at the
    #     AC's 2 s — the default would have let it run its 8 s and pass.
    other = _bootstrapped(tmp_path, "marker")
    with (other / ".gitignore").open("a", encoding="utf-8") as fh:
        fh.write(".marker\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "ignore the marker")
    (other / ".marker").write_text("present\n", encoding="utf-8")
    (other / "tests" / "test_marker.py").write_text(
        "import time\nfrom pathlib import Path\n\n\n"
        "def test_marker():\n"
        "    if not (Path(__file__).resolve().parents[1] / '.marker').exists():\n"
        "        time.sleep(8)\n",
        encoding="utf-8",
    )
    _set_req001_ac(other, "python -m pytest tests/test_marker.py::test_marker", 2)
    monkeypatch.chdir(other)
    refused = CliRunner().invoke(main, ["checkpoint", "REQ-001", "develop"])
    assert refused.exit_code != 0, refused.output
    assert "does not reproduce its green" in refused.output, (
        f"the refusal did not come from the land re-check:\n{refused.output}"
    )
    assert "timed out" in refused.output, refused.output
    assert _FROM_AC1 in refused.output, refused.output
    assert "collects nothing" not in refused.output
    assert Ledger(other).status_of("REQ-001:develop") is not StepStatus.DONE


# -- AC2: the validate artifact gate --------------------------------------------


def _validate_project(root: Path, seconds: float, timeout: int) -> None:
    """A real project on `dev` whose REQ-001 has one artifact AC, develop already closed."""
    req_dir = root / "docs" / "requirements"
    req_dir.mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "tests" / "test_artifact.py").write_text(
        _sleep_test(seconds, evidence=True), encoding="utf-8"
    )
    _write_validate_req(root, timeout)
    write_index(req_dir, [("REQ-001", "REQ-001 title", "OPEN", "–")])
    (root / "docs" / "plans").mkdir(parents=True)
    (root / "docs" / "plans" / "0001-plan.md").write_text("Covers REQ-001.\n", encoding="utf-8")
    Ledger.init(root)
    (root / ".devsteward" / "config.yaml").write_text(_CONFIG, encoding="utf-8")
    _git(root, "init", "-q", "-b", "dev")
    _git(root, "config", "user.email", "req107@devsteward.test")
    _git(root, "config", "user.name", "DevSteward REQ-107 Test")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "scaffold")
    led = Ledger(root)
    led.set_status("REQ-001:develop", StepStatus.DONE)
    led.save()


def _write_validate_req(root: Path, timeout: int) -> None:
    (root / "docs" / "requirements" / "REQ-001.md").write_text(
        _req_text("REQ-001", [
            ("AC1", "python -m pytest tests/test_artifact.py::test_slow", "artifact", timeout),
        ]),
        encoding="utf-8",
    )


def _last_validation(root: Path) -> dict:
    events = [
        json.loads(line)
        for line in (root / ".devsteward" / "events.jsonl").read_text().splitlines()
        if line.strip()
    ]
    return [e for e in events if e["event"] == "validation"][-1]


def test_the_acs_limit_reaches_the_validate_artifact_gate(tmp_path, monkeypatch):
    """AC2, through `steward validate` with only the System Tester session stubbed: the
    artifact AC's `timeout_seconds` is its grading limit, the recorded red names it as a
    timeout, and — re-armed with `steward repeat` — raising it makes the validation green."""
    real_build = cli_mod.build_executor

    def build_with_stubbed_session(*args, **kwargs):
        ex = real_build(*args, **kwargs)
        ex.interactive_runner = lambda *_a, **_kw: 0  # the guided System Tester session
        return ex

    monkeypatch.setattr(cli_mod, "build_executor", build_with_stubbed_session)
    root = tmp_path / "lab"
    root.mkdir()
    _validate_project(root, seconds=8, timeout=2)
    monkeypatch.chdir(root)

    red = CliRunner().invoke(main, ["validate", "REQ-001"])
    assert red.exit_code != 0, red.output
    event = _last_validation(root)
    assert event["ok"] is False
    (ac1,) = [r for r in event["results"] if r["ac"] == "AC1"]
    assert ac1["ok"] is False
    assert "timed out" in ac1["detail"], ac1["detail"]
    assert _FROM_AC1 in ac1["detail"], ac1["detail"]
    assert 1.5 <= _elapsed(ac1["detail"]) < 4, ac1["detail"]
    assert "collected 0 tests" not in ac1["detail"]

    # Only that AC changes: a 3 s proof that captures evidence, under a 30 s limit.
    (root / "tests" / "test_artifact.py").write_text(
        _sleep_test(3, evidence=True), encoding="utf-8"
    )
    _write_validate_req(root, 30)
    rearmed = CliRunner().invoke(main, ["repeat", "REQ-001"])
    assert rearmed.exit_code == 0, rearmed.output
    green = CliRunner().invoke(main, ["validate", "REQ-001"])
    assert green.exit_code == 0, green.output
    assert _last_validation(root)["ok"] is True
    assert Ledger(root).status_of("REQ-001:validate") is StepStatus.DONE
    assert parse_req(root / "docs" / "requirements" / "REQ-001.md").status == "done"


# -- AC3: every gate surface stops the whole tree -------------------------------

#: A process tree that sleeps 60 s. Role ``parent`` (the gate command itself, for the
#: non-pytest case) starts the ``child``; the ``child`` records its PID and starts the
#: ``grandchild``, which records its PID too.
_TREE = """\
import os, subprocess, sys, time
pidfile, role = sys.argv[1], sys.argv[2]
if role != "parent":
    with open(pidfile, "a") as fh:
        fh.write(f"{os.getpid()}\\n")
nxt = {"parent": "child", "child": "grandchild"}.get(role)
if nxt:
    subprocess.Popen([sys.executable, os.path.abspath(__file__), pidfile, nxt])
time.sleep(60)
"""


def _tree_test(tree: Path, pidfile: Path) -> str:
    """A pytest test that starts the child (which starts the grandchild) and sleeps."""
    return (
        "import subprocess, sys, time\n\n\n"
        "def test_tree():\n"
        f"    subprocess.Popen([sys.executable, {str(tree)!r}, {str(pidfile)!r}, 'child'])\n"
        "    time.sleep(60)\n"
    )


def _tree_command(tree: Path, pidfile: Path) -> str:
    """A non-pytest command: a parent that starts the child (which starts the grandchild)."""
    return f"python {tree} {pidfile} parent"


def _alive(pid: int) -> bool:
    """Whether ``pid`` still runs. A zombie has stopped running — it only awaits its reap."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] not in ("Z", "X")


def _pids(pidfile: Path) -> list[int]:
    if not pidfile.exists():
        return []
    return [int(x) for x in pidfile.read_text().split()]


def test_a_timeout_stops_the_whole_tree_and_says_timeout_on_every_gate_surface(
    tmp_path, monkeypatch
):
    """AC3: on each of the five ways the engine runs a gate command, a command that hit its
    limit is stopped with its child and grandchild, and the red is a timeout's red."""
    root = tmp_path / "proj"
    req_dir = root / "docs" / "requirements"
    (root / "tests").mkdir(parents=True)
    req_dir.mkdir(parents=True)
    tree = root / "tree.py"
    tree.write_text(_TREE, encoding="utf-8")
    pidfiles = {
        s: tmp_path / f"pids-{s}.txt"
        for s in ("named", "command", "suite", "recheck", "artifact")
    }
    for surface in ("named", "suite", "recheck", "artifact"):
        (root / "tests" / f"test_tree_{surface}.py").write_text(
            _tree_test(tree, pidfiles[surface]), encoding="utf-8"
        )
    named = "python -m pytest tests/test_tree_named.py::test_tree"
    reqs = {
        "REQ-001": [("AC1", named, "regression", 2)],
        "REQ-002": [("AC1", _tree_command(tree, pidfiles["command"]), "regression", 2)],
        "REQ-003": [("AC1", "python -m pytest tests/test_tree_recheck.py::test_tree",
                     "regression", 2)],
        "REQ-004": [("AC1", "python -m pytest tests/test_tree_artifact.py::test_tree",
                     "artifact", 2)],
    }
    for rid, acs in reqs.items():
        (req_dir / f"{rid}.md").write_text(_req_text(rid, acs), encoding="utf-8")
    Ledger.init(root)
    (root / ".devsteward" / "config.yaml").write_text(_CONFIG, encoding="utf-8")
    _git(root, "init", "-q", "-b", "dev")
    _git(root, "config", "user.email", "req107@devsteward.test")
    _git(root, "config", "user.name", "DevSteward REQ-107 Test")

    steps = {s.id: s for s in ReqStepSource(req_dir).steps()}
    verifier = ReqVerifier(cwd=str(root), full_suite=None)
    ex = build_executor(load_config(root))

    def develop_gate(rid):
        return lambda: verifier.verify(steps[f"{rid}:develop"])[1]

    def full_suite():
        # The suite has no limit of its own: it runs under the engine's one default, lowered.
        monkeypatch.setattr(core_verify, "DEFAULT_GATE_TIMEOUT", 2)
        suite = ReqVerifier(
            cwd=str(root), full_suite="python -m pytest tests/test_tree_suite.py"
        )
        return suite.verify(
            Step(id="REQ-009:develop", command="/advance", verify=("true",), phase="develop")
        )[1]

    def land_recheck():
        return ex._capture_gap(steps["REQ-003:develop"])

    def artifact_gate():
        req = parse_req(req_dir / "REQ-004.md")
        evidence = tmp_path / "evidence"
        evidence.mkdir()
        results, _ok = ReqValidateRoutine(req_dir)._artifact_gate(
            ex, req, list(req.acceptance), evidence
        )
        (row,) = [r for r in results if r["ac"] == "AC1"]
        return row["detail"]

    surfaces = [
        ("named", develop_gate("REQ-001"), _FROM_AC1),
        ("command", develop_gate("REQ-002"), _FROM_AC1),
        ("suite", full_suite, "limit of 2 s, from the default"),
        ("recheck", land_recheck, _FROM_AC1),
        ("artifact", artifact_gate, _FROM_AC1),
    ]
    try:
        for surface, run, source in surfaces:
            detail = run()
            assert detail, f"{surface}: no red came back"
            time.sleep(2)
            pids = _pids(pidfiles[surface])
            assert len(pids) == 2, f"{surface}: the tree never started ({pids})\n{detail}"
            survivors = [p for p in pids if _alive(p)]
            assert not survivors, (
                f"{surface}: {survivors} still running 2 s after the red\n{detail}"
            )
            assert "timed out" in detail, f"{surface}: {detail}"
            assert source in detail, f"{surface}: {detail}"
            _elapsed(detail)
            assert "collected 0 tests" not in detail, f"{surface}: {detail}"
            assert "collects nothing" not in detail, f"{surface}: {detail}"
            if "from the default" in detail:
                assert "`timeout_seconds`" in detail, f"{surface}: {detail}"
    finally:
        for pidfile in pidfiles.values():
            for pid in _pids(pidfile):
                try:
                    os.kill(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass


# -- AC4: lint ------------------------------------------------------------------


def test_lint_refuses_a_timeout_that_is_not_a_positive_whole_number(tmp_path):
    """AC4: one lint problem per unusable `timeout_seconds`, naming the REQ and the AC; a
    long valid limit and an absent key are clean."""
    req_dir = tmp_path / "docs" / "requirements"
    req_dir.mkdir(parents=True)
    bad = {"AC1": "0", "AC2": "-5", "AC3": "1.5", "AC4": '"2h"', "AC5": "true"}
    acs = [(ac, "true", "regression", value) for ac, value in bad.items()]
    acs += [("AC6", "true", "regression", 8100), ("AC7", "true", "regression", None)]
    (req_dir / "REQ-001.md").write_text(_req_text("REQ-001", acs), encoding="utf-8")
    write_index(req_dir, [("REQ-001", "REQ-001 title", "OPEN", "–")])
    Ledger.init(tmp_path)
    (tmp_path / ".devsteward" / "config.yaml").write_text(_CONFIG, encoding="utf-8")

    problems = [p for p in lint(load_config(tmp_path)) if "timeout_seconds" in p]
    for ac in bad:
        named = [p for p in problems if p.startswith("REQ-001:") and f" {ac} " in p]
        assert len(named) == 1, f"{ac}: expected one problem, got {named} of {problems}"
    assert len(problems) == len(bad), problems
    assert not [p for p in problems if " AC6 " in p or " AC7 " in p], problems
