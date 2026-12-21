"""Tests for disposable document view state."""

import json
import os
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from mark2gtk.view_state import (
    DocumentViewState, OutlineState, ViewStateCache, WindowState, cache_path,
)


class ViewStateCacheTests(unittest.TestCase):
    """Test XDG paths, persistence, validation, and eviction."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "mark2view" / "view-state.json"
        self.cache = ViewStateCache(self.path)

    def test_xdg_cache_and_missing_document_defaults(self):
        """Use only absolute XDG overrides and restore defaults after deletion."""
        with patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.directory)}):
            self.assertEqual(cache_path(), self.path)
        with patch.dict(
            os.environ, {"XDG_CACHE_HOME": "relative", "HOME": str(self.directory)}
        ):
            self.assertEqual(
                cache_path(), self.directory / ".cache/mark2view/view-state.json"
            )
        document = self.directory / "first.md"
        self.assertEqual(self.cache.load(document), DocumentViewState())
        self.cache.save(document, DocumentViewState(False, 1.2, 0.35))
        self.path.unlink()
        self.assertEqual(self.cache.load(document), DocumentViewState())

    def test_independent_documents_and_resolved_paths(self):
        """Keep all three preferences per document, resolving equivalent paths."""
        first = self.directory / "first.md"
        second = self.directory / "second.md"
        state = DocumentViewState(
            False, 1.2, 0.35,
            OutlineState(["root", "child"], "selected", 0.6), 300,
            WindowState(800, 600, -100, 80, True, True),
        )
        self.cache.save(first, state)
        ViewStateCache(self.path).save(second, DocumentViewState(True, 0.8, 1.0))
        self.assertEqual(self.cache.load(first.parent / "." / first.name), state)
        self.assertEqual(self.cache.load(second), DocumentViewState(True, 0.8, 1.0))
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertIn("last_used", data[str(first)])
        self.assertFalse((self.directory / "mark2view/settings.json").exists())

    def test_legacy_cache_defaults_and_independent_mutable_outline_states(self):
        """Read old cache entries and never share mutable expansion lists."""
        self.path.parent.mkdir(parents=True)
        self.path.write_text(
            json.dumps({
                "/tmp/document.md": {
                    "side_pane": False, "zoom": 1.2, "reading_position": 0.4,
                    "last_used": "2026-01-01T00:00:00Z",
                }
            }),
            encoding="utf-8",
        )
        self.assertEqual(
            self.cache.load(Path("/tmp/document.md")), DocumentViewState(False, 1.2, 0.4)
        )
        first, second = DocumentViewState(), DocumentViewState()
        first.outline.expanded.append("root")
        self.assertEqual(second.outline.expanded, [])

    def test_evicts_oldest_and_refreshes_last_use_at_actual_limit(self):
        """Retain exactly 1,000 entries, including a recently reopened old one."""
        self.path.parent.mkdir(parents=True)
        data = {}
        for index in range(1001):
            data[f"/tmp/document-{index}.md"] = {
                **asdict(DocumentViewState()),
                "last_used": f"2026-01-01T00:{index // 60:02d}:{index % 60:02d}+00:00",
            }
        self.path.write_text(json.dumps(data), encoding="utf-8")
        self.cache.save(Path("/tmp/document-0.md"), DocumentViewState(False, 2.0, 0.5))
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(len(saved), 1000)
        self.assertNotIn("/tmp/document-1.md", saved)
        self.assertIn("/tmp/document-0.md", saved)
        self.assertIn("/tmp/document-1000.md", saved)

    def test_invalid_cache_is_reported_and_not_overwritten(self):
        """Reject malformed JSON and invalid, nonfinite, or boolean numbers."""
        self.path.parent.mkdir(parents=True)
        entry = {**asdict(DocumentViewState()), "last_used": "2026-01-01T00:00:00Z"}
        invalid_entries = [
            {**entry, "side_pane": "false"},
            {**entry, "zoom": True},
            {**entry, "zoom": 5.1},
            {**entry, "zoom": float("nan")},
            {**entry, "reading_position": -0.1},
            {**entry, "last_used": "2026-01-01"},
            {**entry, "outline": []},
            {**entry, "outline": {"expanded": [1]}},
            {**entry, "outline": {"selected": True}},
            {**entry, "outline": {"scroll": 1.1}},
            {**entry, "pane_width": False},
            {**entry, "window": {"width": -1}},
            {**entry, "window": {"x": 0}},
            {**entry, "window": {"x": 2**31, "y": 0}},
            {**entry, "window": {"maximized": "true"}},
            {**entry, "window": {"fullscreen": 1}},
        ]
        contents = ["{", "[]"] + [
            json.dumps({"/tmp/document.md": item}) for item in invalid_entries
        ]
        for content in contents:
            with self.subTest(content=content):
                self.path.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.cache.load(Path("/tmp/document.md"))
                with self.assertRaises(ValueError):
                    self.cache.save(Path("/tmp/document.md"), DocumentViewState())
                self.assertEqual(self.path.read_text(encoding="utf-8"), content)

    def test_failed_write_preserves_previous_state_and_cleans_temporary_file(self):
        """Keep the previous cache when atomic replacement fails."""
        document = Path("/tmp/document.md")
        self.cache.save(document, DocumentViewState())
        original = self.path.read_text(encoding="utf-8")
        with patch("mark2gtk.settings.os.replace", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.cache.save(document, DocumentViewState(False, 1.2, 0.3))
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)
        self.assertEqual(list(self.path.parent.glob(".view-state-*")), [])
