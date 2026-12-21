"""Tests for the GTK Markdown viewer."""

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mark2gtk.viewer import Gtk, Viewer, WebKit2, application_icon, main, menu_icon


class ApplicationIconTests(unittest.TestCase):
    """Test application icon loading."""

    def test_loads_mark2viewer_icon(self):
        """Load the SVG icon when it is available."""
        window = Mock()

        result = application_icon(window)

        self.assertTrue(result)
        icon_path = window.set_icon_from_file.call_args.args[0]
        self.assertTrue(icon_path.endswith("assets/mark2viewer.svg"))


class MenuIconTests(unittest.TestCase):
    """Test menu icon selection and updates."""

    def test_selects_first_available_icon_and_updates_on_theme_change(self):
        """Prefer available icon variants and react to theme changes."""
        names = ("xsi-test-symbolic", "test-symbolic", "test")
        theme = Mock()
        available = set(names)
        theme.has_icon.side_effect = lambda name: name in available
        theme.connect.return_value = 42
        image = Mock()

        with (
            patch("mark2gtk.viewer.Gtk.IconTheme.get_for_screen", return_value=theme),
            patch("mark2gtk.viewer.Gtk.Image", return_value=image),
        ):
            result = menu_icon(Mock(), *names)

        self.assertIs(result, image)
        image.set_from_icon_name.assert_called_with(names[0], Gtk.IconSize.MENU)
        changed = theme.connect.call_args.args[1]

        available.remove(names[0])
        changed(theme)
        image.set_from_icon_name.assert_called_with(names[1], Gtk.IconSize.MENU)

        available.remove(names[1])
        changed(theme)
        image.set_from_icon_name.assert_called_with(names[2], Gtk.IconSize.MENU)

        available.clear()
        with self.assertLogs("mark2gtk.viewer", level="WARNING"):
            changed(theme)
        image.set_from_icon_name.assert_called_with(names[2], Gtk.IconSize.MENU)

        destroy = image.connect.call_args.args[1]
        destroy(image)
        theme.disconnect.assert_called_once_with(42)


class ViewerTests(unittest.TestCase):
    """Test viewer actions and document handling."""

    def test_command_line_file_is_opened_on_activation(self):
        """Open the command-line document when the application activates."""
        app = Mock()
        window = Mock()
        with (
            patch("sys.argv", ["mark2viewer", "document.md"]),
            patch("mark2gtk.viewer.Gtk.Application", return_value=app),
            patch("mark2gtk.viewer.Viewer", return_value=window),
        ):
            main()
            activate = app.connect.call_args.args[1]
            activate(app)
        window.open_path.assert_called_once_with(Path("document.md"))
        window.show_all.assert_called_once()

    def test_quit_closes_window(self):
        """Close the viewer when Quit is activated."""
        window = Mock()

        Viewer.on_quit(window, None)

        window.close.assert_called_once_with()

    def test_open_uses_file_uri_and_monitors_document_directory(self):
        """Load a document with its file URI and monitor its directory."""
        window = Mock()
        window.file_monitor = None
        window.reload_source_id = 0
        path = Path("/tmp/markdown document.md")
        directory = Mock()
        monitor = directory.monitor_directory.return_value
        with patch("mark2gtk.viewer.render_file", return_value="<html></html>"):
            with patch("mark2gtk.viewer.Gio.File.new_for_path", return_value=directory) as new_file:
                Viewer.open_path(window, path)
        self.assertEqual(window.path, path)
        window.webview.load_html.assert_called_once_with("<html></html>", path.as_uri())
        new_file.assert_called_once_with(str(path.parent))
        directory.monitor_directory.assert_called_once()
        monitor.connect.assert_called_once_with("changed", window.on_file_changed)

    def test_changed_document_schedules_debounced_reload(self):
        """Schedule a reload when the monitored document changes."""
        window = Mock()
        window.path = Path("/tmp/document.md")
        window.reload_source_id = 0
        changed_file = Mock()
        changed_file.get_path.return_value = str(window.path)

        with patch("mark2gtk.viewer.GLib.timeout_add", return_value=12) as timeout_add:
            Viewer.on_file_changed(window, None, changed_file, None, None)

        self.assertEqual(window.reload_source_id, 12)
        timeout_add.assert_called_once_with(
            150, window._reload_modified_file  # pylint: disable=protected-access
        )

    def test_automatic_reload_renders_current_document(self):
        """Render and load the current document on automatic reload."""
        window = Mock()
        window.path = Path("/tmp/document.md")
        window.reload_source_id = 12

        with patch("mark2gtk.viewer.render_file", return_value="<html>updated</html>"):
            result = Viewer._reload_modified_file(window)  # pylint: disable=protected-access

        self.assertFalse(result)
        self.assertEqual(window.reload_source_id, 0)
        window.webview.load_html.assert_called_once_with(
            "<html>updated</html>", window.path.as_uri()
        )

    def test_failed_open_preserves_document(self):
        """Keep the current document when opening another fails."""
        window = Mock()
        window.path = Path("/tmp/existing.md")
        with patch("mark2gtk.viewer.render_file", side_effect=OSError("unreadable")):
            with self.assertLogs("mark2gtk.viewer", level="ERROR"):
                Viewer.open_path(window, Path("/tmp/missing.md"))
        self.assertEqual(window.path, Path("/tmp/existing.md"))
        window.webview.load_html.assert_not_called()
        window.show_error.assert_called_once()

    def test_fragment_stays_in_document_and_other_links_open_externally(self):
        """Keep fragment links local and open other links externally."""
        window = Mock()
        window.path = Path("/tmp/document.md")
        decision = Mock()
        action = decision.get_navigation_action.return_value
        action.get_navigation_type.return_value = WebKit2.NavigationType.LINK_CLICKED
        request = action.get_request.return_value
        request.get_uri.return_value = window.path.as_uri() + "#heading"

        with patch("mark2gtk.viewer.Gtk.show_uri_on_window") as open_uri:
            result = Viewer.on_decide_policy(
                window, None, decision, WebKit2.PolicyDecisionType.NAVIGATION_ACTION
            )
            self.assertFalse(result)
            decision.ignore.assert_not_called()
            open_uri.assert_not_called()

            request.get_uri.return_value = "https://example.com/"
            result = Viewer.on_decide_policy(
                window, None, decision, WebKit2.PolicyDecisionType.NAVIGATION_ACTION
            )
            self.assertTrue(result)
            decision.ignore.assert_called_once()
            open_uri.assert_called_once()


if __name__ == "__main__":
    unittest.main()
