"""Disposable, per-document view state in the XDG cache."""

import fcntl
import math
import os
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path

from mark2gtk.settings import read_json, write_json

MAX_DOCUMENTS = 1000


def cache_path() -> Path:
    """Return the XDG cache location, ignoring relative overrides."""
    cache_home = os.environ.get("XDG_CACHE_HOME", "")
    if not cache_home or not Path(cache_home).is_absolute():
        cache_home = str(Path.home() / ".cache")
    return Path(cache_home) / "mark2view" / "view-state.json"


def bounded_number(value, lower: float, upper: float) -> bool:
    """Check a finite numeric value without accepting booleans."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and lower <= value <= upper
        and math.isfinite(value)
    )


def integer(value, lower: int, upper: int) -> bool:
    """Validate a GTK integer without accepting booleans."""
    return isinstance(value, int) and not isinstance(value, bool) and lower <= value <= upper


@dataclass
class OutlineState:
    """Expanded heading identities, selection, and outline scroll position."""

    expanded: list[str] = field(default_factory=list)
    selected: str | None = None
    scroll: float = 0.0

    @classmethod
    def from_dict(cls, data: dict) -> "OutlineState":
        """Accept older entries while validating any saved outline state."""
        if not isinstance(data, dict):
            raise ValueError("Document 'outline' must be a JSON object")
        expanded = data.get("expanded", [])
        selected = data.get("selected")
        scroll = data.get("scroll", 0.0)
        if not isinstance(expanded, list) or not all(
            isinstance(key, str) for key in expanded
        ):
            raise ValueError("Outline 'expanded' must be a list of heading identities")
        if selected is not None and not isinstance(selected, str):
            raise ValueError("Outline 'selected' must be a heading identity or null")
        if not bounded_number(scroll, 0.0, 1.0):
            raise ValueError("Outline 'scroll' must be between 0 and 1")
        return cls(expanded.copy(), selected, scroll)


@dataclass
class WindowState:
    """Normal window geometry and window-manager modes."""

    width: int = 900
    height: int = 700
    x: int | None = None
    y: int | None = None
    maximized: bool = False
    fullscreen: bool = False

    @classmethod
    def from_dict(cls, data: dict) -> "WindowState":
        """Validate geometry and modes, supplying legacy defaults."""
        if not isinstance(data, dict):
            raise ValueError("Document 'window' must be a JSON object")
        state = cls(**{item.name: data[item.name] for item in fields(cls) if item.name in data})
        if not integer(state.width, 1, 2**31 - 1) or not integer(
            state.height, 1, 2**31 - 1
        ):
            raise ValueError("Window dimensions must be positive GTK integers")
        if (state.x is None) != (state.y is None) or any(
            value is not None and not integer(value, -(2**31), 2**31 - 1)
            for value in (state.x, state.y)
        ):
            raise ValueError("Window coordinates must be GTK integers or both null")
        if not isinstance(state.maximized, bool) or not isinstance(state.fullscreen, bool):
            raise ValueError("Window modes must be booleans")
        return state


@dataclass
class DocumentViewState:
    """The last view of a document, independent of application settings."""

    side_pane: bool = True
    zoom: float = 1.0
    reading_position: float = 0.0
    outline: OutlineState = field(default_factory=OutlineState)
    pane_width: int = 220
    window: WindowState = field(default_factory=WindowState)

    @classmethod
    def from_dict(cls, data: dict) -> "DocumentViewState":
        """Validate cached values before applying them to the viewer."""
        if not isinstance(data, dict):
            raise ValueError("Document view state must be a JSON object")
        if not isinstance(data.get("side_pane"), bool):
            raise ValueError("Document 'side_pane' must be a boolean")
        if not bounded_number(data.get("zoom"), 0.25, 5.0):
            raise ValueError("Document 'zoom' must be between 0.25 and 5.0")
        if not bounded_number(data.get("reading_position"), 0.0, 1.0):
            raise ValueError("Document 'reading_position' must be between 0 and 1")
        pane_width = data.get("pane_width", 220)
        if not integer(pane_width, 1, 2**31 - 1):
            raise ValueError("Document 'pane_width' must be a positive GTK integer")
        return cls(
            data["side_pane"], data["zoom"], data["reading_position"],
            OutlineState.from_dict(data.get("outline", {})),
            pane_width, WindowState.from_dict(data.get("window", {})),
        )


class ViewStateCache:
    """Read and atomically update a bounded document-state registry."""

    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict:
        data = read_json(self.path)
        for key, entry in data.items():
            if not Path(key).is_absolute():
                raise ValueError("Cached document paths must be absolute")
            DocumentViewState.from_dict(entry)
            self._last_used(entry)
        return data

    @staticmethod
    def _last_used(entry: dict) -> datetime:
        timestamp = entry.get("last_used")
        if not isinstance(timestamp, str):
            raise ValueError("Document 'last_used' must be an ISO timestamp")
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("Document 'last_used' must include a timezone")
        return parsed

    def load(self, document: Path) -> DocumentViewState:
        """Return a document's cached state or visible, 100%, top defaults."""
        entry = self._read().get(str(document.expanduser().resolve()))
        return DocumentViewState() if entry is None else DocumentViewState.from_dict(entry)

    def save(self, document: Path, state: DocumentViewState) -> None:
        """Update last use and evict the least recently used excess entries."""
        entry = asdict(state)
        DocumentViewState.from_dict(entry)
        entry["last_used"] = datetime.now(timezone.utc).isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".json.lock").open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = self._read()
            data[str(document.expanduser().resolve())] = entry
            recent = sorted(
                data, key=lambda key: self._last_used(data[key]), reverse=True
            )[:MAX_DOCUMENTS]
            write_json(self.path, {key: data[key] for key in recent})
