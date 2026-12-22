"""REQ-110 — `steward sync` moves a project to the current model standard and names every
custom pin it leaves alone.

Everything runs through the CLI on a stamped project. A mutable copy of the bundled templates
stands in for the installed engine, so a change of the standard can be exercised repeatedly.
The standard's *current* values are read off that copy, never written down here: the next
model release must not turn these tests red.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from devsteward import cli, modelstd, skillsync
from devsteward.config import load_config
from devsteward.dashboard.model import project_status

#: The 2026-10-25 standard, as the surveyed projects hold it.
OCTOBER = {
    "model": "claude-opus-5-5",
    "effort": "xhigh",
    "steps.repair.model": "claude-sonnet-5",
    "steps.repair.effort": "high",
    "steps.validate.model": "claude-opus-5-5",
    "steps.validate.effort": "medium",
}

FLOW = """\
# our own header — kept, übrigens
profile: req
claude:
  permission_mode: auto   # ours
  model: {model}  # top
  effort: "{effort}"
  steps:
    repair:   {{model: {repair_model}, effort: {repair_effort}}}
    validate: {{model: '{validate_model}', effort: {validate_effort}}}  # tester

git: {{production_branch: main,   integration_branch: dev}}
"""

BLOCK = """\
profile: req
claude:
  model: {model}
  effort: {effort}
  steps:
    validate:
      effort: {validate_effort}
      model: {validate_model}   # block style
    repair:
      model: "{repair_model}"

      effort: {repair_effort}
  permission_mode: dangerously-skip
"""


def _render(layout: str, values: dict[str, str]) -> str:
    return layout.format(**{k.removeprefix("steps.").replace(".", "_"): v for k, v in values.items()})


@pytest.fixture
def templates(tmp_path, monkeypatch) -> Path:
    dst = tmp_path / "templates"
    shutil.copytree(cli._package_templates(), dst)
    monkeypatch.setattr(cli, "_package_templates", lambda: dst)
    return dst


@pytest.fixture
def project(tmp_path, templates, monkeypatch) -> Path:
    target = tmp_path / "consumer"
    result = CliRunner().invoke(cli.main, ["new", str(target)])
    assert result.exit_code == 0, result.output
    monkeypatch.chdir(target)
    return target


def _config(project: Path) -> Path:
    return project / ".devsteward" / "config.yaml"


def _write(project: Path, text: str) -> None:
    _config(project).write_bytes(text.encode("utf-8"))


def _read(project: Path) -> str:
    return _config(project).read_bytes().decode("utf-8")


def _forget_record(project: Path) -> None:
    """Make the project one of those stamped before records existed."""
    path = skillsync.lock_path(project)
    data = json.loads(path.read_text(encoding="utf-8"))
    del data[skillsync.MODEL_RECORD_KEY]
    path.write_text(json.dumps(data), encoding="utf-8")


def _advance(templates: Path, old: str, new: str) -> None:
    """Ship a new standard: replace one value throughout the template's config."""
    path = templates / ".devsteward" / "config.yaml.tmpl"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def _run(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(cli.main, list(args))
    assert result.exit_code == code, result.output
    return result.output


def _reported(output: str, key: str) -> str:
    """The one line about ``claude.<key>``."""
    lines = [ln for ln in output.splitlines() if f" claude.{key}: " in ln]
    assert len(lines) == 1, f"expected one line for {key}:\n{output}"
    return lines[0]


# -- AC1 ----------------------------------------------------------------------


@pytest.mark.parametrize("layout", [FLOW, BLOCK, FLOW.replace("\n", "\r\n")],
                         ids=["flow", "block", "flow-crlf"])
def test_sync_moves_a_project_on_the_previous_standard(project, templates, layout):
    current = modelstd.standard(templates)
    assert set(current) == set(OCTOBER)
    changed = {k for k in current if current[k] != OCTOBER[k]}
    assert changed, "the template has moved on since October"

    _write(project, _render(layout, OCTOBER))
    _forget_record(project)
    out = _run("sync")

    assert _read(project) == _render(layout, current), "only the values moved"
    for key in changed:
        assert f"{OCTOBER[key]} → {current[key]}" in _reported(out, key)
    assert out.count("→") == len(changed)
    assert "custom" not in out

    lock = skillsync.lock_path(project).read_bytes()
    again = _run("sync")
    assert "all engine-owned artifacts in-sync" in again
    assert _read(project) == _render(layout, current)
    assert skillsync.lock_path(project).read_bytes() == lock


# -- AC2 ----------------------------------------------------------------------


def test_sync_keeps_and_names_custom_values(project, templates):
    current = modelstd.standard(templates)

    # A lowered effort does not hold the models back.
    _write(project, _render(FLOW, {**OCTOBER, "effort": "low"}))
    _forget_record(project)
    expected = _render(FLOW, {**current, "effort": "low"})
    for args in (["sync"], ["sync"], ["sync", "--force"]):  # the later runs move nothing
        out = _run(*args)
        assert _read(project) == expected
        line = _reported(out, "effort")
        assert "custom" in line and "low" in line and current["effort"] in line
        assert "configuration was kept" in out and ".devsteward/config.yaml" in out
        assert "in-sync" not in out

    # A missing model is not filled in, and an added step override is not removed.
    text = "\n".join(
        ln for ln in _render(FLOW, current).splitlines() if not ln.startswith("  model:")
    ).replace("  steps:", "  steps:\n    develop: {model: my-own-model}")
    _write(project, text)
    for args in (["sync"], ["sync", "--force"]):
        out = _run(*args)
        assert _read(project) == text
        missing = _reported(out, "model")
        assert "custom" in missing and "not set" in missing and current["model"] in missing
        added = _reported(out, "steps.develop.model")
        assert "custom" in added and "my-own-model" in added
        assert "in-sync" not in out


# -- AC3 ----------------------------------------------------------------------


def test_a_value_set_back_after_sync_is_a_pin(project, templates):
    current = modelstd.standard(templates)
    _write(project, _render(BLOCK, OCTOBER))
    _forget_record(project)
    _run("sync")
    assert _read(project) == _render(BLOCK, current)

    pinned = {**current, "steps.validate.model": OCTOBER["steps.validate.model"]}
    _write(project, _render(BLOCK, pinned))
    assert "custom" in _reported(_run("sync"), "steps.validate.model")
    assert _read(project) == _render(BLOCK, pinned)

    # The standard changes twice more; everything but the pin follows, each time.
    for release in ("next-top-model", "later-top-model"):
        _advance(templates, modelstd.standard(templates)["model"], release)
        out = _run("sync")
        assert "custom" in _reported(out, "steps.validate.model")
        assert f"→ {release}" in _reported(out, "model")
        assert _read(project) == _render(BLOCK, {**pinned, "model": release})


# -- AC4 ----------------------------------------------------------------------


def _named_behind(project: Path, templates: Path) -> bool:
    """Whether status and the dashboard name the model standard — they must agree."""
    status = [ln for ln in _run("status").splitlines() if "model standard" in ln]
    drift = project_status(load_config(project), templates).drift
    if status:
        assert "stale" in status[0] and "steward sync" in status[0]
    assert bool(status) == ((skillsync.MODEL_DRIFT_NAME, "stale") in drift)
    return bool(status)


def test_new_project_has_a_record_and_status_reports_behind(project, templates):
    before = modelstd.standard(templates)
    assert skillsync.read_model_record(project) == before
    assert not _named_behind(project, templates)

    _advance(templates, before["model"], "next-top-model")
    assert _named_behind(project, templates)
    out = _run("sync")
    assert f"{before['model']} → next-top-model" in _reported(out, "model")
    assert load_config(project).model == "next-top-model"
    assert skillsync.read_model_record(project) == modelstd.standard(templates)
    assert not _named_behind(project, templates)

    # A custom value is not "behind".
    _write(project, _read(project).replace("effort: xhigh", "effort: low"))
    assert load_config(project).effort == "low"
    assert not _named_behind(project, templates)


# -- AC5 ----------------------------------------------------------------------


def test_sync_restores_config_when_the_edit_does_not_verify(project, templates):
    """A YAML anchor shared with a key that is not the engine's: moving the model would change
    that key too, so the edited file does not load to the intended values."""
    text = _render(FLOW, OCTOBER).replace(
        "  model: claude-opus-5-5", "  model: &top claude-opus-5-5"
    ) + "ours: {reviewer: *top}\n"
    _write(project, text)
    _forget_record(project)

    for _ in range(2):  # the failure is not mistaken for a pin on the next run
        out = _run("sync", code=1)
        assert _read(project) == text
        assert "model standard not applied" in out
        assert "→" not in out and "custom" not in out
        assert _named_behind(project, templates)

    # Without the foreign alias the same anchored value moves.
    _write(project, text.replace("*top", "someone"))
    _run("sync")
    assert load_config(project).model == modelstd.standard(templates)["model"]
    assert load_config(project).raw["ours"]["reviewer"] == "someone"
