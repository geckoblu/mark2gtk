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


class Settings:
    """Read and update the viewer's configuration file."""

    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict:
        try:
            with self.path.open(encoding="utf-8") as file:
                data = json.load(file)
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict):
            raise ValueError("Settings must be a JSON object")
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
        return {key: view.get(key, True) for key in ("menubar", "toolbar")}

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
            temporary_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=self.path.parent,
                    prefix=".settings-", delete=False,
                ) as file:
                    temporary_path = Path(file.name)
                    json.dump(data, file, indent=2)
                    file.write("\n")
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temporary_path, self.path)
            finally:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)
