"""Tests for document rendering requests and monitoring."""

# pylint: disable=protected-access

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mark2.api import HTMLDocument
from mark2gtk.document import Document
from mark2gtk.viewer import Viewer
from mark2gtk.view_state import DocumentViewState


class DocumentTests(unittest.TestCase):
    """Test document lifecycle coordination."""

    def test_open_uses_file_uri_and_monitors_document_directory(self):
        """Load a document with its file URI and monitor its directory."""
        window = Mock()
        window.path = None
        window.document_generation = 0
        window.destroyed = False
        window.close_pending = False
        window.state_cache.load.return_value = DocumentViewState()
        window._capture_position.side_effect = lambda callback: callback()
        lifecycle = Document(window)
        self.addCleanup(lifecycle.close)
        window.document = lifecycle
        window._display_document.side_effect = lambda *args: Viewer._display_document(
            window, *args
        )
        document = HTMLDocument("<html></html>", [(1, "Heading", "toc_id_1")])
        path = Path("/tmp/markdown document.md")
        directory = Mock()
        monitor = directory.monitor_directory.return_value
        with (
            patch("mark2gtk.document.Gio.File.new_for_path", return_value=directory) as new_file,
            patch.object(lifecycle, "_request_render") as request,
        ):
            request.side_effect = lambda requested_path, opening: lifecycle._render_finished(
                requested_path, document, None,
                (lifecycle.render_request, lifecycle.open_request, opening),
            )
            lifecycle.open_path(path)
        self.assertEqual(window.path, path)
        window.webview.load_html.assert_called_once_with("<html></html>", path.as_uri())
        window.outline.populate.assert_called_once_with([(1, "Heading", "toc_id_1")])
        new_file.assert_called_once_with(str(path.parent))
        directory.monitor_directory.assert_called_once()
        monitor.connect.assert_called_once()
        self.assertEqual(monitor.connect.call_args.args[0], "changed")
        self.assertTrue(callable(monitor.connect.call_args.args[1]))

    def test_changed_document_schedules_debounced_reload(self):
        """Schedule a reload when the monitored document changes."""
        window = Mock()
        window.path = Path("/tmp/document.md")
        lifecycle = Document(window)
        self.addCleanup(lifecycle.close)
        changed_file = Mock()
        changed_file.get_path.return_value = str(window.path)
        with (
            patch("mark2gtk.document.GLib.timeout_add", return_value=12) as timeout_add,
            patch("mark2gtk.document.GLib.source_remove"),
        ):
            lifecycle.on_file_changed(None, changed_file, None, None)
            self.assertEqual(lifecycle.reload_source_id, 12)
            timeout_add.assert_called_once_with(150, lifecycle.reload_modified_file)
            lifecycle._stop_watching()

    def test_automatic_reload_renders_current_document(self):
        """Render and load the current document on automatic reload."""
        window = Mock()
        window.path = Path("/tmp/document.md")
        window.document_generation = 0
        window.destroyed = False
        window.close_pending = False
        window._capture_position.side_effect = lambda callback: callback()
        lifecycle = Document(window)
        self.addCleanup(lifecycle.close)
        lifecycle.reload_source_id = 12
        window._reload_document.side_effect = lambda *args: Viewer._reload_document(
            window, *args
        )
        document = HTMLDocument("<html>updated</html>", [(1, "Updated", "toc_id_1")])
        with patch.object(lifecycle, "_request_render") as request:
            request.side_effect = lambda path, opening: lifecycle._render_finished(
                path, document, None,
                (lifecycle.render_request, lifecycle.open_request, opening),
            )
            result = lifecycle.reload_modified_file()
        self.assertFalse(result)
        self.assertEqual(lifecycle.reload_source_id, 0)
        window.webview.load_html.assert_called_once_with(
            "<html>updated</html>", window.path.as_uri()
        )
        window.outline.populate.assert_called_once_with([(1, "Updated", "toc_id_1")])

    def test_failed_open_preserves_document(self):
        """Keep the current document when opening another fails."""
        window = Mock()
        window.path = Path("/tmp/existing.md")
        window.destroyed = window.close_pending = False
        lifecycle = Document(window)
        self.addCleanup(lifecycle.close)
        with (
            patch.object(lifecycle, "_request_render") as request,
            self.assertLogs("mark2gtk.document", level="ERROR"),
        ):
            request.side_effect = lambda path, opening: lifecycle._render_finished(
                path, None, OSError("unreadable"),
                (lifecycle.render_request, lifecycle.open_request, opening),
            )
            lifecycle.open_path(Path("/tmp/missing.md"))
        self.assertEqual(window.path, Path("/tmp/existing.md"))
        self.assertEqual(lifecycle.displayed_request, lifecycle.open_request)
        window.webview.load_html.assert_not_called()
        window.show_error.assert_called_once()

    def test_reload_does_not_cancel_a_pending_document_switch(self):
        """Leave a queued document switch untouched by file-monitor reloads."""
        window = Mock()
        window.path = Path("/tmp/current.md")
        lifecycle = Document(window)
        self.addCleanup(lifecycle.close)
        lifecycle.open_request = 2
        lifecycle.displayed_request = 1
        self.assertFalse(lifecycle.reload_modified_file())
        window._capture_position.assert_not_called()
        window.webview.load_html.assert_not_called()

    def test_stale_render_after_position_capture_is_discarded(self):
        """Do not display a render superseded while a position capture is pending."""
        window = Mock()
        window.path = Path("/tmp/current.md")
        window.destroyed = window.close_pending = False
        lifecycle = Document(window)
        self.addCleanup(lifecycle.close)
        lifecycle.open_request = lifecycle.render_request = 1
        document = HTMLDocument("<html></html>", [])

        lifecycle._render_finished(Path("/tmp/first.md"), document, None, (1, 1, True))
        display = window._capture_position.call_args.args[0]
        lifecycle.open_request = 2
        display()

        window._display_document.assert_not_called()

    def test_outdated_results_are_ignored(self):
        """Do not show errors or replace a document for a superseded request."""
        window = Mock()
        window.destroyed = window.close_pending = False
        lifecycle = Document(window)
        self.addCleanup(lifecycle.close)
        lifecycle.render_request = lifecycle.open_request = 2
        self.assertFalse(
            lifecycle._render_finished(
                Path("/tmp/old.md"), None, OSError("old"), (1, 1, True)
            )
        )
        window.show_error.assert_not_called()
        window._capture_position.assert_not_called()

    def test_file_change_during_failed_open_is_reloaded(self):
        """Keep tracking changes to the current file while another open fails."""
        window = Mock()
        window.path = Path("/tmp/current.md")
        window.destroyed = window.close_pending = False
        lifecycle = Document(window)
        self.addCleanup(lifecycle.close)
        lifecycle.open_request = lifecycle.render_request = 2
        lifecycle.displayed_request = 1
        changed = Mock()
        changed.get_path.return_value = str(window.path)
        with patch.object(lifecycle, "schedule_reload") as schedule:
            lifecycle.on_file_changed(None, changed, None, None)
            self.assertTrue(lifecycle.reload_after_open)
            with self.assertLogs("mark2gtk.document", level="ERROR"):
                lifecycle._render_finished(
                    Path("/tmp/missing.md"), None, OSError("missing"), (2, 2, True)
                )
            self.assertEqual(lifecycle.displayed_request, 2)
            schedule.assert_called_once_with()

    def test_file_change_invalidates_a_reload_before_debounce(self):
        """An earlier render must not display while a newer reload is pending."""
        window = Mock()
        window.path = Path("/tmp/current.md")
        window.destroyed = window.close_pending = False
        lifecycle = Document(window)
        self.addCleanup(lifecycle.close)
        lifecycle.open_request = lifecycle.displayed_request = 1
        lifecycle.render_request = 2
        changed = Mock()
        changed.get_path.return_value = str(window.path)
        with patch.object(lifecycle, "schedule_reload") as schedule:
            lifecycle.on_file_changed(None, changed, None, None)
            self.assertEqual(lifecycle.render_request, 3)
            lifecycle._render_finished(
                window.path, HTMLDocument("<html></html>", []), None, (2, 1, False)
            )
            window._capture_position.assert_not_called()
            schedule.assert_called_once_with()
