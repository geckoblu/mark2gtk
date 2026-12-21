"""Tests for persisted viewer settings."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mark2gtk.settings import Settings, settings_path


class SettingsTests(unittest.TestCase):
    """Test view configuration loading and saving."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "mark2view" / "settings.json"
        self.settings = Settings(self.path)

    def test_xdg_path_and_default(self):
        """Respect absolute XDG paths and ignore relative paths."""
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": self.directory.name}):
            self.assertEqual(settings_path(), self.path)
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative", "HOME": self.directory.name}):
            self.assertEqual(
                settings_path(), Path(self.directory.name) / ".config/mark2view/settings.json"
            )
        self.assertEqual(
            self.settings.load_view(),
            {"menubar": True, "toolbar": True},
        )

    def test_persist_independent_changes_and_preserve_other_settings(self):
        """Update one preference at a time without discarding other values."""
        self.path.parent.mkdir(parents=True)
        self.path.write_text('{"other": 5, "view": {"extra": "kept"}}', encoding="utf-8")
        self.settings.save_view("menubar", False)
        Settings(self.path).save_view("toolbar", False)

        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8")),
            {
                "other": 5,
                "view": {
                    "extra": "kept",
                    "menubar": False,
                    "toolbar": False,
                },
            },
        )
        self.assertEqual(
            self.settings.load_view(),
            {"menubar": False, "toolbar": False},
        )

    def test_invalid_settings_are_not_overwritten(self):
        """Reject invalid JSON or view values instead of overwriting them."""
        self.path.parent.mkdir(parents=True)
        for content in (
            '{',
            '{"view": []}',
            '{"view": {"menubar": "false"}}',
        ):
            with self.subTest(content=content):
                self.path.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.settings.load_view()
                with self.assertRaises(ValueError):
                    self.settings.save_view("toolbar", False)
                self.assertEqual(self.path.read_text(encoding="utf-8"), content)

    def test_failed_replace_preserves_existing_file(self):
        """Leave the previous settings intact when writing fails."""
        self.settings.save_view("menubar", False)
        original = self.path.read_text(encoding="utf-8")
        with patch("mark2gtk.settings.os.replace", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.settings.save_view("toolbar", False)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)
        self.assertEqual(list(self.path.parent.glob(".settings-*")), [])
