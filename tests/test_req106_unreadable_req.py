"""REQ-106 AC3 — an unreadable REQ shrinks to an error line.

``load_project`` promises that one broken artifact degrades its part of the page instead of
hiding the project. The backlog part broke that promise: when the REQ corpus failed to load, it
re-parsed the corpus itself, and that error escaped as a 500. The overview loads every project,
so one unreadable REQ anywhere took the overview down for all of them. A REQ file read while
another process rewrites it is the same case. That is the empty file here.
"""

from __future__ import annotations

import html as html_mod
from collections import Counter
from pathlib import Path

import pytest

from devsteward.cli import _package_templates
from devsteward.config import load_config
from devsteward.core.ledger import Ledger
from devsteward.profiles.req import backlog as bl

from conftest import write_index, write_req

pytest.importorskip("flask")  # the `dashboard` extra is a declared requirement of this gate

_BACKLOG = (
    "# Backlog\n\n| Handle | Need | Origin |\n|---|---|---|\n"
    "| the-need | The thing I want. | operator |\n\n"
    "## Acceptance criteria\n\n### the-need\n- It works for me.\n"
)


def _project(base: Path, name: str, second_req: str | None):
    """A stamped project with a backlog and REQ-001; ``second_req`` is REQ-002's raw text,
    or ``None`` for a healthy project with a parseable REQ-002."""
    root = base / name
    root.mkdir(parents=True)
    Ledger.init(root, profile="req")
    (root / ".devsteward" / "config.yaml").write_text(
        "profile: req\nrequirements_dir: docs/requirements\n"
        "index_file: docs/requirements/REQUIREMENTS_INDEX.md\nbacklog_file: docs/BACKLOG.md\n"
        "accounts:\n  provider: single\n",
        encoding="utf-8",
    )
    cfg = load_config(root)
    write_req(cfg.req_dir, "REQ-001", status="done", backlog_refs=["the-need"])
    write_req(cfg.req_dir, "REQ-002", status="open")
    if second_req is not None:
        (cfg.req_dir / "REQ-002.md").write_text(second_req, encoding="utf-8")
    write_index(cfg.req_dir, [("REQ-001", "one", "DONE", "–"), ("REQ-002", "two", "OPEN", "–")])
    cfg.backlog_path.write_text(_BACKLOG, encoding="utf-8")
    return cfg


@pytest.fixture
def base(tmp_path: Path) -> Path:
    base = tmp_path / "projects"
    _project(base, "broken", "---\nid: [unclosed\nstatus: open\n---\n\n## Context\n")
    _project(base, "empty", "")  # a half-written file
    _project(base, "healthy", None)
    return base


@pytest.fixture
def client(base: Path):
    from devsteward.dashboard.app import create_app

    app = create_app(base, templates_root=_package_templates())
    app.config["TESTING"] = True
    return app.test_client()


def _page(client, path: str) -> str:
    resp = client.get(path)
    assert resp.status_code == 200, (path, resp.status_code)
    return html_mod.unescape(resp.get_data(as_text=True))


def test_an_unreadable_req_shrinks_to_an_error_line_and_the_overview_survives(base, client, monkeypatch):
    import devsteward.profiles.req.reqfile as reqfile

    parsed: Counter[Path] = Counter()
    real = reqfile.parse_req

    def counting(path):
        parsed[Path(path)] += 1
        return real(path)

    monkeypatch.setattr(reqfile, "parse_req", counting)

    overview = _page(client, "/")
    for name in ("broken", "empty", "healthy"):
        assert f"/p/{name}" in overview, name
    assert max(parsed.values()) == 1, parsed

    for name, error in (("broken", "invalid YAML frontmatter"),
                        ("empty", "missing YAML frontmatter")):
        parsed.clear()
        page = _page(client, f"/p/{name}")
        assert max(parsed.values()) == 1, parsed
        bad = str(base / name / "docs" / "requirements" / "REQ-002.md")
        assert f"requirements: {bad}: {error}" in page, page
        assert "item states cannot be derived without the REQs" in page
        assert "No items yet" not in page

    page = _page(client, "/p/healthy")
    cfg = load_config(base / "healthy")
    (standing,) = bl.bits(cfg).standings()
    assert f'class="badge b-{standing.state}">{bl.describe(standing)}<' in page
    assert "cannot be derived" not in page
