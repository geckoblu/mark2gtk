"""Tests for the GTK Markdown viewer."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mark2gtk.viewer import (
    Gdk, Gio, Gtk, Viewer, WebKit2, application_icon, main, menu_icon,
)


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
        window.restore_view_settings.assert_called_once()

    def test_quit_closes_window(self):
        """Close the viewer when Quit is activated."""
        window = Mock()

        Viewer.on_quit(window, None)

        window.close.assert_called_once_with()

    def test_zoom_is_bounded_and_original_size_resets_it(self):
        """Adjust zoom safely and restore the default with Original size."""
        window = Mock()
        window.webview.get_zoom_level.return_value = 4.9
        Viewer.on_zoom(window, None, 1.2)
        window.webview.set_zoom_level.assert_called_with(5.0)
        window.webview.get_zoom_level.return_value = 0.26
        Viewer.on_zoom(window, None, 1 / 1.2)
        window.webview.set_zoom_level.assert_called_with(0.25)
        Viewer.on_original_size(window, None)
        window.webview.set_zoom_level.assert_called_with(1.0)

    def test_fullscreen_menu_tracks_window_manager(self):
        """Synchronize fullscreen state when changed outside the menu."""
        window = Mock()
        event = Mock(
            changed_mask=Gdk.WindowState.FULLSCREEN,
            new_window_state=Gdk.WindowState.FULLSCREEN,
        )
        self.assertFalse(Viewer.on_window_state(window, None, event))
        window.fullscreen_item.set_active.assert_called_once_with(True)
        window.fullscreen_item.handler_block.assert_called_once_with(
            window.fullscreen_handler_id
        )
        window.fullscreen_item.handler_unblock.assert_called_once_with(
            window.fullscreen_handler_id
        )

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


@unittest.skipUnless(Gtk.init_check()[0], "GTK display is not available")
class ViewMenuTests(unittest.TestCase):
    """Test view-menu construction and window-wide shortcuts."""

    @classmethod
    def setUpClass(cls):
        cls.app = Gtk.Application(
            application_id="io.github.geckoblu.mark2view.test",
            flags=Gio.ApplicationFlags.NON_UNIQUE,
        )
        if not cls.app.register(None):
            raise RuntimeError("Could not register the test application")

    def setUp(self):
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {"XDG_CONFIG_HOME": directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.settings_file = Path(directory.name) / "mark2view" / "settings.json"

    def test_view_menu_and_shortcuts(self):
        """Show the requested entries and keep shortcuts available when hidden."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.menu_bar.show_all()

        menu = window.menu_bar.get_children()[1].get_submenu()
        items = menu.get_children()
        self.assertEqual(
            [item.get_label() for item in items],
            ["Menubar", "Toolbar", "Side Pane", "", "Fullscreen", "",
             "Zoom in", "Zoom out", "Original size"],
        )
        self.assertTrue(items[1].get_sensitive())
        self.assertFalse(items[2].get_sensitive())
        self.assertIsInstance(items[8], Gtk.ImageMenuItem)
        image = items[8].get_image()
        self.assertIsInstance(image, Gtk.Image)
        self.assertIn(
            image.get_icon_name()[0],
            ("xsi-zoom-original-symbolic", "zoom-original-symbolic", "zoom-original"),
        )
        self.assertTrue(items[8].get_always_show_image())

        modifiers = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        self.assertTrue(Gtk.accel_groups_activate(window, Gdk.KEY_m, modifiers))
        self.assertFalse(window.menu_bar.get_visible())
        self.assertTrue(
            Gtk.accel_groups_activate(window, Gdk.KEY_equal, Gdk.ModifierType.CONTROL_MASK)
        )
        self.assertAlmostEqual(window.webview.get_zoom_level(), 1.2)
        self.assertTrue(
            Gtk.accel_groups_activate(window, Gdk.KEY_0, Gdk.ModifierType.CONTROL_MASK)
        )
        self.assertAlmostEqual(window.webview.get_zoom_level(), 1.0)
        self.assertTrue(Gtk.accel_groups_activate(window, Gdk.KEY_m, modifiers))
        self.assertTrue(window.menu_bar.get_visible())

    def test_zoom_toolbar_and_visibility(self):
        """Keep right-aligned toolbar buttons linked to the zoom actions."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.menu_bar.show_all()
        window.toolbar.show_all()

        self.assertEqual(window.toolbar.get_icon_size(), Gtk.IconSize.MENU)
        items = [window.toolbar.get_nth_item(i) for i in range(window.toolbar.get_n_items())]
        self.assertEqual(len(items), 4)
        self.assertTrue(items[0].get_expand())
        self.assertFalse(items[0].get_draw())
        self.assertEqual(
            [item.get_label() for item in items[1:]],
            ["Zoom out", "Zoom in", "Original size"],
        )
        menu = window.menu_bar.get_children()[1].get_submenu()
        menu_items = menu.get_children()
        for button, menu_item in zip(items[1:], (menu_items[7], menu_items[6], menu_items[8])):
            self.assertEqual(
                button.get_icon_widget().get_icon_name()[0],
                menu_item.get_image().get_icon_name()[0],
            )
        items[1].emit("clicked")
        self.assertAlmostEqual(window.webview.get_zoom_level(), 1 / 1.2)
        items[2].emit("clicked")
        self.assertAlmostEqual(window.webview.get_zoom_level(), 1.0)
        window.webview.set_zoom_level(2.0)
        items[3].emit("clicked")
        self.assertAlmostEqual(window.webview.get_zoom_level(), 1.0)

        toolbar_item = menu.get_children()[1]
        self.assertTrue(toolbar_item.get_active())
        toolbar_item.set_active(False)
        self.assertFalse(window.toolbar.get_visible())
        toolbar_item.set_active(True)
        self.assertTrue(window.toolbar.get_visible())

    def test_visibility_persists_across_windows(self):
        """Restore both hidden bars and allow the menubar to be shown again."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.show_all()
        window.restore_view_settings()
        menu = window.menu_bar.get_children()[1].get_submenu()
        menubar_item, toolbar_item = menu.get_children()[:2]
        toolbar_item.set_active(False)
        menubar_item.set_active(False)
        self.assertEqual(
            json.loads(self.settings_file.read_text(encoding="utf-8")),
            {"view": {"menubar": False, "toolbar": False}},
        )

        restored = Viewer(self.app)
        self.addCleanup(restored.destroy)
        restored.show_all()
        restored.restore_view_settings()
        self.assertFalse(restored.menu_bar.get_visible())
        self.assertFalse(restored.toolbar.get_visible())
        modifiers = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        menu = restored.menu_bar.get_children()[1].get_submenu()
        self.assertEqual(menu.get_children()[1].get_child().get_accel(), (Gdk.KEY_t, modifiers))
        self.assertTrue(Gtk.accel_groups_activate(restored, Gdk.KEY_t, modifiers))
        self.assertTrue(restored.toolbar.get_visible())
        self.assertTrue(
            json.loads(self.settings_file.read_text(encoding="utf-8"))["view"]["toolbar"]
        )
        self.assertTrue(Gtk.accel_groups_activate(restored, Gdk.KEY_t, modifiers))
        self.assertFalse(restored.toolbar.get_visible())
        self.assertFalse(
            json.loads(self.settings_file.read_text(encoding="utf-8"))["view"]["toolbar"]
        )
        self.assertTrue(Gtk.accel_groups_activate(restored, Gdk.KEY_m, modifiers))
        self.assertTrue(restored.menu_bar.get_visible())
        menu = restored.menu_bar.get_children()[1].get_submenu()
        menu.get_children()[1].set_active(True)
        self.assertTrue(restored.toolbar.get_visible())
        self.assertEqual(
            json.loads(self.settings_file.read_text(encoding="utf-8")),
            {"view": {"menubar": True, "toolbar": True}},
        )

    def test_invalid_settings_are_reported(self):
        """Report invalid configuration and do not overwrite it."""
        self.settings_file.parent.mkdir(parents=True)
        self.settings_file.write_text("{", encoding="utf-8")
        with self.assertLogs("mark2gtk.viewer", level="ERROR"):
            window = Viewer(self.app)
        self.addCleanup(window.destroy)
        with patch.object(window, "show_error") as show_error:
            window.restore_view_settings()
        show_error.assert_called_once()
        self.assertEqual(self.settings_file.read_text(encoding="utf-8"), "{")

    def test_save_failure_is_reported(self):
        """Report a failed save without preventing a visibility change."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.show_all()
        menu = window.menu_bar.get_children()[1].get_submenu()
        with (
            patch.object(window.settings, "save_view", side_effect=OSError("write failed")),
            patch.object(window, "show_error") as show_error,
            self.assertLogs("mark2gtk.viewer", level="ERROR"),
        ):
            menu.get_children()[1].set_active(False)
        self.assertFalse(window.toolbar.get_visible())
        show_error.assert_called_once_with("Could not save view settings.", "write failed")


if __name__ == "__main__":
    unittest.main()
