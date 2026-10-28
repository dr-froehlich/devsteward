"""REQ-106 AC4 — a backlog item's acceptance criteria can be given when it is added.

``backlog-edit`` took criteria and ``backlog-add`` did not, so the dashboard's add form had no
box for them. The owner typed them into the need as ``- AC`` bullets instead; REQ-100's fold
stored the need as one line and joined them. REQ-093 Decision 7 makes criteria optional at
capture, never forbidden. Both surfaces now take them, through one function, and write the
same bytes.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from devsteward.cli import _package_templates, main
from devsteward.config import load_config
from devsteward.core.ledger import Ledger

from conftest import write_index, write_req

pytest.importorskip("flask")  # the `dashboard` extra is a declared requirement of this gate

_SEED = (
    "# Backlog\n\nSeed prose.\n\n| Handle | Need | Origin |\n|---|---|---|\n"
    "| before-it | Something before. | operator |\n\n"
    "## Acceptance criteria\n\n### before-it\n- A criterion before.\n\n"
    "## Notes\n\nTrailing prose that must survive.\n"
)


def _project(root: Path):
    root.mkdir(parents=True)
    Ledger.init(root, profile="req")
    (root / ".devsteward" / "config.yaml").write_text(
        "profile: req\nrequirements_dir: docs/requirements\n"
        "index_file: docs/requirements/REQUIREMENTS_INDEX.md\nbacklog_file: docs/BACKLOG.md\n"
        "accounts:\n  provider: single\n",
        encoding="utf-8",
    )
    cfg = load_config(root)
    write_req(cfg.req_dir, "REQ-001", status="done")
    write_index(cfg.req_dir, [("REQ-001", "one", "DONE", "–")])
    cfg.backlog_path.write_text(_SEED, encoding="utf-8")
    return cfg


def _cli(cwd: Path, *args: str):
    old = os.getcwd()
    os.chdir(cwd)
    try:
        return CliRunner().invoke(main, list(args))
    finally:
        os.chdir(old)


@pytest.fixture
def base(tmp_path: Path) -> Path:
    base = tmp_path / "projects"
    _project(base / "by-cli")
    _project(base / "by-page")
    return base


@pytest.fixture
def client(base: Path):
    from devsteward.dashboard.app import create_app

    app = create_app(base, templates_root=_package_templates())
    app.config["TESTING"] = True
    return app.test_client()


def test_backlog_add_with_criteria_cli_and_dashboard_write_the_same_file(base, client):
    cli_root, page_root = base / "by-cli", base / "by-page"

    # The add form offers the box, labelled as on the edit form.
    form = client.get("/p/by-page").get_data(as_text=True)
    add_form = form[form.index("Add a need"):]
    assert 'name="criteria"' in add_form and "Acceptance criteria (one per line)" in add_form

    res = _cli(cli_root, "backlog-add", "--handle", "new-need",
               "--criterion", "First criterion", "--criterion", "Second criterion",
               "The new need.")
    assert res.exit_code == 0, res.output
    resp = client.post("/p/by-page/backlog/add", data={
        "need": "The new need.", "handle": "new-need", "origin": "operator",
        "criteria": "First criterion\r\n\r\n- Second criterion\r\n",
    })
    assert resp.status_code == 302

    cli_text = load_config(cli_root).backlog_path.read_text(encoding="utf-8")
    page_text = load_config(page_root).backlog_path.read_text(encoding="utf-8")
    assert cli_text == page_text
    assert "### new-need\n- First criterion\n- Second criterion\n" in cli_text
    assert cli_text.endswith("## Notes\n\nTrailing prose that must survive.\n")

    listed = _cli(cli_root, "backlog-list").output
    assert "First criterion" in listed and "Second criterion" in listed, listed

    # A criterion typed over several lines is folded to one and loses no words (REQ-100).
    res = _cli(cli_root, "backlog-add", "--handle", "folded-need",
               "--criterion", "Line one\r\nline two\nline three", "A folded need.")
    assert res.exit_code == 0, res.output
    assert "### folded-need\n- Line one line two line three\n" in load_config(
        cli_root).backlog_path.read_text(encoding="utf-8")

    # No criteria, from either surface: no block, exactly as before.
    before_cli = load_config(cli_root).backlog_path.read_text(encoding="utf-8")
    assert _cli(cli_root, "backlog-add", "--handle", "bare-need", "A bare need.").exit_code == 0
    after_cli = load_config(cli_root).backlog_path.read_text(encoding="utf-8")
    assert "### bare-need" not in after_cli
    assert after_cli.count("\n") == before_cli.count("\n") + 1  # the row, nothing else

    before_page = load_config(page_root).backlog_path.read_text(encoding="utf-8")
    resp = client.post("/p/by-page/backlog/add", data={
        "need": "A bare need.", "handle": "bare-need", "origin": "operator", "criteria": "",
    })
    assert resp.status_code == 302
    after_page = load_config(page_root).backlog_path.read_text(encoding="utf-8")
    assert "### bare-need" not in after_page
    assert after_page.count("\n") == before_page.count("\n") + 1
