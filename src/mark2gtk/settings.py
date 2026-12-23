"""Persistent viewer settings."""

import fcntl
import json
import os
import tempfile
from pathlib import Path
from typing import Literal

ViewSetting = Literal["menubar", "toolbar"]


def settings_path() -> Path:
    """Return the viewer's XDG configuration path."""
    config_home = os.environ.get("XDG_CONFIG_HOME", "")
    if not config_home or not Path(config_home).is_absolute():
        config_home = str(Path.home() / ".config")
    return Path(config_home) / "mark2view" / "settings.json"


def read_json(path: Path) -> dict:
    """Read a JSON object, treating a missing file as empty."""
    try:
        with path.open(encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return data


def write_json(path: Path, data: dict) -> None:
    """Atomically replace a JSON file while holding the caller's lock."""
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.stem}-", delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(data, file, indent=2, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


class Settings:
    """Read and update the viewer's configuration file."""

    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict:
        data = read_json(self.path)
        view = data.get("view", {})
        if not isinstance(view, dict):
            raise ValueError("Settings 'view' must be a JSON object")
        for key in ("menubar", "toolbar"):
            if key in view and not isinstance(view[key], bool):
                raise ValueError(f"Settings 'view.{key}' must be a boolean")
        return data

    def load_view(self) -> dict[str, bool]:
        """Return the saved view preferences, using visible defaults."""
        view = self._read().get("view", {})
        return {
            key: view.get(key, True)
            for key in ("menubar", "toolbar")
        }

    def save_view(self, name: ViewSetting, visible: bool) -> None:
        """Atomically update one view preference without losing other settings."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_name(self.path.name + ".lock")
        with lock_path.open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = self._read()
            view = data.setdefault("view", {})
            view.setdefault("menubar", True)
            view.setdefault("toolbar", True)
            view[name] = visible
            write_json(self.path, data)

    def load_recent_files(self) -> list[Path]:
        """Return up to ten recently opened document paths, newest first."""
        recent_files = self._validated_recent_files(self._read())
        return [Path(path) for path in recent_files[:10]]

    def save_recent_file(self, path: Path) -> None:
        """Move a successfully opened document to the front of the recent list."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_name(self.path.name + ".lock")
        with lock_path.open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = self._read()
            recent_files = self._validated_recent_files(data)
            recent_files = [str(path)] + [
                recent_path
                for recent_path in recent_files
                if recent_path != str(path)
            ]
            data["recent_files"] = recent_files[:10]
            write_json(self.path, data)

    @staticmethod
    def _validated_recent_files(data: dict) -> list[str]:
        """Return recent paths after validating their persisted representation."""
        recent_files = data.get("recent_files", [])
        if not isinstance(recent_files, list) or not all(
            isinstance(path, str) for path in recent_files
        ):
            raise ValueError("Settings 'recent_files' must be a list of paths")
        return recent_files
