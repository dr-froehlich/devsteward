"""The model standard: which model and effort the engine ships per session kind (REQ-110).

The stamped ``.devsteward/config.yaml`` belongs to the project, but the ``model``/``effort``
values in its ``claude:`` block age with Anthropic's releases. This module tells a value the
project merely still has from one it chose, and moves only the former. Three reference points
per value, like the stamped artifacts in :mod:`devsteward.skillsync`:

* the **project's** value in ``config.yaml``,
* the **recorded** standard, the one sync last applied (kept in ``stamped.lock``),
* the **current** standard, read off the installed template.

Each value is judged separately (Decision 3) under a flat key relative to ``claude:`` —
``model``, ``effort``, ``steps.repair.model``. No other config key is read or written. The
record is passed in; reading and writing the lock stays in :mod:`~devsteward.skillsync`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.nodes import MappingNode, Node, ScalarNode

from .config import CONFIG_FILE
from .core.ledger import LEDGER_DIRNAME

#: The two settings of a ``claude:`` block (and of each ``steps.<kind>``) that make up the
#: standard. Everything else there, ``permission_mode`` included, is the project's (Decision 1).
SETTINGS = ("model", "effort")
#: The standards shipped before records existed — a closed list (Decision 6).
SHIPPED_FILE = Path(__file__).parent / "schema" / "model_standards.yaml"


class State(str, Enum):
    IN_SYNC = "in-sync"
    BEHIND = "behind"
    CUSTOM = "custom"


@dataclass(frozen=True)
class Value:
    """One value's standing. ``None`` means not set — by the project, or by the standard."""

    key: str
    value: str | None
    standard: str | None
    state: State

    @property
    def config_key(self) -> str:
        return f"claude.{self.key}"


@dataclass
class ModelSync:
    """What a sync did to the model values."""

    moved: list[Value] = field(default_factory=list)
    custom: list[Value] = field(default_factory=list)
    error: str | None = None


class EditFailed(Exception):
    """The in-place edit did not load to the intended values; the original is back."""


def config_path(root: Path) -> Path:
    return Path(root) / LEDGER_DIRNAME / CONFIG_FILE


def _load(text: str):
    return YAML(typ="safe", pure=True).load(text)


def _read(path: Path) -> str:
    """The file's text with its line endings intact."""
    return path.read_bytes().decode("utf-8")


def _flatten(document) -> dict[str, str]:
    """The set model values of a loaded config document, by flat key."""
    block = document.get("claude") if isinstance(document, dict) else None
    if not isinstance(block, dict):
        return {}
    steps = block.get("steps")
    levels = [("", block)]
    if isinstance(steps, dict):
        levels += [(f"steps.{k}.", v) for k, v in steps.items() if isinstance(v, dict)]
    # An empty value counts as not set, exactly as `Config.model` reads it.
    return {
        f"{prefix}{name}": str(level[name])
        for prefix, level in levels
        for name in SETTINGS
        if level.get(name) not in (None, "")
    }


def standard(templates_root: Path) -> dict[str, str]:
    """The current standard, or ``{}`` when the template ships no config."""
    path = Path(templates_root) / LEDGER_DIRNAME / f"{CONFIG_FILE}.tmpl"
    return _flatten(_load(_read(path))) if path.is_file() else {}


def shipped_before_records() -> list[dict[str, str]]:
    return [_flatten(entry) for entry in _load(_read(SHIPPED_FILE))]


def classify(
    root: Path, templates_root: Path, record: dict[str, str] | None
) -> list[Value]:
    """Judge every model value of the project at ``root``, the standard's keys first."""
    current = standard(templates_root)
    if not current:
        return []
    path = config_path(root)
    project = _flatten(_load(_read(path))) if path.is_file() else {}
    baselines = [record] if record is not None else shipped_before_records()

    out: list[Value] = []
    for key in [*current, *(k for k in project if k not in current)]:
        value, target = project.get(key), current.get(key)
        if value is None or target is None:
            state = State.CUSTOM  # Decision 7: never filled in, never removed
        elif value == target:
            state = State.IN_SYNC
        elif any(value == b.get(key) for b in baselines):
            state = State.BEHIND
        else:
            state = State.CUSTOM
        out.append(Value(key, value, target, state))
    return out


# -- the in-place edit --------------------------------------------------------


def _child(node: Node | None, name: str) -> Node | None:
    if isinstance(node, MappingNode):
        for key, value in node.value:
            if isinstance(key, ScalarNode) and key.value == name:
                return value
    return None


def _token(text: str, node: Node | None, value: str) -> tuple[int, int] | None:
    """The span of ``value`` itself in ``text``, without its quotes or anchor."""
    if not isinstance(node, ScalarNode):
        return None
    pattern = re.compile(rf"""(?:&\S+\s+)?(["']?)({re.escape(value)})\1""")
    match = pattern.match(text, node.start_mark.index)
    return match.span(2) if match else None


def _edited(text: str, values: list[Value]) -> str:
    """``text`` with each value's token replaced by its standard, every other byte kept."""
    document = YAML().compose(text)
    edits: dict[tuple[int, int], str] = {}
    for v in values:
        node = _child(document, "claude")
        for name in v.key.split("."):
            node = _child(node, name)
        span = _token(text, node, v.value or "")
        if span is None:
            raise EditFailed(f"{v.config_key} could not be located in the file")
        edits[span] = v.standard or ""  # aliases of one anchor share a span
    for (start, end), new in sorted(edits.items(), reverse=True):
        text = text[:start] + new + text[end:]
    return text


def _intended(document: dict, values: list[Value]) -> dict:
    def put(node: dict, path: list[str], new: str | None) -> dict:
        head, *rest = path
        return {**node, head: put(node[head], rest, new) if rest else new}

    for v in values:
        document = put(document, ["claude", *v.key.split(".")], v.standard)
    return document


def move(root: Path, values: list[Value]) -> None:
    """Set ``values`` to their standard in ``config.yaml``, verified by loading (Decision 9).

    The whole document is compared, not only the moved values, so an edit that reaches another
    key (a shared YAML anchor) is caught too. On any mismatch the original bytes are restored
    and :class:`EditFailed` is raised.
    """
    path = config_path(root)
    original = path.read_bytes()
    text = original.decode("utf-8")
    edited = _edited(text, values)
    intended = _intended(_load(text), values)
    verified = False
    try:
        path.write_bytes(edited.encode("utf-8"))
        try:
            verified = _load(_read(path)) == intended
        except YAMLError:
            pass  # not loadable is not verified
    finally:
        if not verified:
            path.write_bytes(original)
    if not verified:
        raise EditFailed("the edited file does not load to the intended values")
