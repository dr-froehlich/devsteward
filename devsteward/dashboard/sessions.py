"""The Claude Code sessions panel (REQ-108) — every session on this box, no web framework here.

The source is ``claude agents --json`` and nothing else (Decision 1): the interface Claude Code
documents for scripts, never its undocumented session registry or transcripts, never a hook.
It is the **one** ``claude`` command the dashboard ever runs, and only as a read (Decision 2):
listing sessions starts none, so REQ-097's boundary — the page never runs a Claude session —
stands, and so does its rule that no action runs ``claude`` at all.

The list carries no "status since" time, so how long a session has been in its status is the
dashboard's own observation (Decision 3), kept by a :class:`Tracker` that lives only in the
running process. Every field is checked strictly (Decision 8): a changed output format shows up
as the panel's error line, never as silently empty rows.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..core.verify import _kill_group

#: The one ``claude`` command the dashboard runs (Decision 2).
COMMAND = ("claude", "agents", "--json")
_SHOWN = "`claude agents --json`"

#: How long a read may take before the panel gives up on it (Decision 8).
TIMEOUT_SECONDS = 10.0

#: A read further than this from the previous successful one forgets every session first, as a
#: restart does (Decision 3's gap rule): two reload periods of the overview's 60 s refresh.
MAX_GAP_SECONDS = 120.0

#: The fields every element must carry as a non-empty string (Decision 8).
REQUIRED = ("sessionId", "cwd", "status")

#: Panel order (Requirement): waiting, then idle, then busy, then any other status.
_RANK = {"waiting": 0, "idle": 1, "busy": 2}


class SessionsUnreadable(Exception):
    """The session list could not be read; the message names the cause in words."""


def read_agents(timeout: float = TIMEOUT_SECONDS) -> list[dict]:
    """Run ``claude agents --json`` once and return its array, every element checked.

    ``claude`` is looked up on PATH at call time. It leads a process group of its own, and a
    read that outlives ``timeout`` stops that whole group (REQ-107's kill), so nothing it
    started is left behind.
    """
    try:
        proc = subprocess.Popen(
            list(COMMAND), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True,
        )
    except FileNotFoundError:
        raise SessionsUnreadable("no `claude` on PATH") from None
    except OSError as exc:
        raise SessionsUnreadable(f"{_SHOWN} could not be started: {exc}") from None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        raise SessionsUnreadable(f"{_SHOWN} did not answer within {timeout:g} s") from None
    except BaseException:
        _kill_group(proc)
        raise
    if proc.returncode != 0:
        detail = next((ln.strip() for ln in (err or "").splitlines() if ln.strip()), "")
        raise SessionsUnreadable(
            f"{_SHOWN} exited {proc.returncode}" + (f": {detail}" if detail else "")
        )
    try:
        data = json.loads(out)
    except ValueError:
        raise SessionsUnreadable(f"{_SHOWN} printed text that is not JSON") from None
    if not isinstance(data, list):
        raise SessionsUnreadable(f"{_SHOWN} printed JSON that is not an array")
    for i, element in enumerate(data, start=1):
        if not isinstance(element, dict):
            raise SessionsUnreadable(f"{_SHOWN}: element {i} of {len(data)} is not an object")
        for key in REQUIRED:
            value = element.get(key)
            if not isinstance(value, str) or not value:
                raise SessionsUnreadable(f"{_SHOWN}: element {i} of {len(data)} has no `{key}`")
    return data


def _waiting_for(element: dict) -> str | None:
    """Claude Code's own waiting reason, verbatim (Decision 7); ``None`` when it gives none."""
    value = element.get("waitingFor")
    if value is None or value == "":
        return None
    return value if isinstance(value, str) else json.dumps(value)


# -- for how long (Decision 3) ----------------------------------------------------------


@dataclass(frozen=True)
class Seen:
    """What the dashboard knows about one session's current status."""

    pair: tuple[str, str | None]
    #: When the dashboard first saw this pair for this session.
    since: float
    #: True when the dashboard saw the pair begin; False when it was already in place at the
    #: first sight, so the count is a lower bound.
    exact: bool


@dataclass
class Tracker:
    """Per ``sessionId``, the (status, waitingFor) pair last seen and when it was first seen.

    It lives in the running process only: a restart starts every count again as a lower bound.
    So does a read more than ``max_gap`` after the previous successful one — the dashboard only
    looks while the overview is loaded, and a change first seen after an unobserved gap did not
    happen at the moment it was seen. A failed read is not a read and never reaches here.
    """

    max_gap: float = MAX_GAP_SECONDS
    _seen: dict[str, Seen] = field(default_factory=dict)
    _last_read: float | None = None

    def observe(self, agents: list[dict], now: float) -> dict[str, Seen]:
        if self._last_read is None or now - self._last_read > self.max_gap:
            self._seen = {}
        seen: dict[str, Seen] = {}
        for element in agents:
            sid = element["sessionId"]
            pair = (element["status"], _waiting_for(element))
            before = self._seen.get(sid)
            if before is None:
                seen[sid] = Seen(pair, now, exact=False)
            elif before.pair != pair:
                seen[sid] = Seen(pair, now, exact=True)
            else:
                seen[sid] = before
        self._seen = seen  # a session missing from the list is forgotten
        self._last_read = now
        return dict(seen)


def format_duration(seconds: float, exact: bool) -> str:
    """``45 s``, ``4 min``, ``1 h 05 min`` — prefixed ``≥`` when the count is a lower bound."""
    s = max(0, int(seconds))
    if s < 60:
        text = f"{s} s"
    elif s < 3600:
        text = f"{s // 60} min"
    else:
        text = f"{s // 3600} h {s % 3600 // 60:02d} min"
    return text if exact else f"≥ {text}"


# -- the panel ------------------------------------------------------------------------------


@dataclass
class SessionRow:
    session_id: str
    cwd: str
    #: The cwd with the home directory written as ``~``.
    folder: str
    name: str
    status: str
    waiting_for: str | None
    #: The stamped project under the root the cwd lies in, else ``None``.
    project: str | None
    since: float
    exact: bool
    now: float

    @property
    def duration(self) -> str:
        return format_duration(self.now - self.since, self.exact)


@dataclass
class SessionsPanel:
    rows: list[SessionRow]
    #: The cause, in words, when the list could not be read (Decision 8).
    error: str = ""


def tilde(cwd: str, home: Path) -> str:
    """``cwd`` with the home directory written as ``~``."""
    h = str(home).rstrip("/")
    if not h:
        return cwd
    if cwd == h:
        return "~"
    if cwd.startswith(h + "/"):
        return "~" + cwd[len(h):]
    return cwd


def _within(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def project_of(cwd: str, projects: dict[str, tuple[Path, ...]]) -> str | None:
    """The stamped project ``cwd`` lies in (the folder itself or a subfolder), else ``None``.

    ``projects`` maps each stamped project's name to its folder under the root **and** that
    folder resolved. Both sides are compared as given and as resolved, because a project
    folder under the root may be a symlink (on this box, into ``/mnt/c``) and Claude Code
    reports a session's cwd by whichever path it was started in (live proof, 2026-11-28).
    """
    paths = [Path(os.path.normpath(cwd))]
    try:
        paths.append(Path(cwd).resolve())
    except OSError:
        pass
    for name, folders in projects.items():
        if any(_within(p, f) for p in paths for f in folders):
            return name
    return None


def project_folders(stamped: dict[str, Path]) -> dict[str, tuple[Path, ...]]:
    """Each stamped project's folder as scanned and resolved — resolved once per read."""
    out: dict[str, tuple[Path, ...]] = {}
    for name, folder in stamped.items():
        try:
            out[name] = (folder, folder.resolve())
        except OSError:
            out[name] = (folder,)
    return out


def read_panel(tracker: Tracker, stamped: dict[str, Path], *,
               timeout: float = TIMEOUT_SECONDS, now: float | None = None,
               home: Path | None = None) -> SessionsPanel:
    """Read the list once and build the panel's rows; an unreadable list leaves the tracker
    untouched and returns the cause as the panel's one error line.

    ``stamped`` maps each stamped project under the root to its folder, which a session's
    folder is linked against."""
    try:
        agents = read_agents(timeout)
    except SessionsUnreadable as exc:
        return SessionsPanel([], str(exc))
    now = time.time() if now is None else now
    home = Path.home() if home is None else home
    seen = tracker.observe(agents, now)
    projects = project_folders(stamped)
    rows: list[SessionRow] = []
    for element in agents:
        sid = element["sessionId"]
        cwd = element["cwd"]
        name = element.get("name")
        mark = seen[sid]
        rows.append(SessionRow(
            session_id=sid, cwd=cwd, folder=tilde(cwd, home),
            name=name if isinstance(name, str) else "",
            status=element["status"], waiting_for=_waiting_for(element),
            project=project_of(cwd, projects),
            since=mark.since, exact=mark.exact, now=now,
        ))
    rows.sort(key=lambda r: (_RANK.get(r.status, len(_RANK)), r.status, r.folder, r.name))
    return SessionsPanel(rows)
