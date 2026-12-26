"""Tests for the GTK Markdown viewer."""

# pylint: disable=protected-access

import json
import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from mark2.api import HTMLDocument, render_html
from mark2gtk.viewer import (
    Gdk, Gio, GLib, Gtk, Viewer, WebKit2, application_icon, main, menu_icon,
)
from mark2gtk.view_state import DocumentViewState, WindowState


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
        self.assertTrue(window.startup_pending)
        window.show_all.assert_not_called()
        window.restore_view_settings.assert_not_called()

    def test_activation_without_a_file_shows_the_empty_viewer(self):
        """Show the viewer immediately when no startup document is provided."""
        app = Mock()
        window = Mock()
        with (
            patch("sys.argv", ["mark2viewer"]),
            patch("mark2gtk.viewer.Gtk.Application", return_value=app),
            patch("mark2gtk.viewer.Viewer", return_value=window),
        ):
            main()
            activate = app.connect.call_args.args[1]
            activate(app)
        window.show_all.assert_called_once()
        window.restore_view_settings.assert_called_once()
        window.open_path.assert_not_called()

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
        window.path = None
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
        window.path = None
        window.file_monitor = None
        window.pending_file_monitor = None
        window.pending_file_changed = False
        window.reload_source_id = 0
        window.open_request = 0
        window.render_request = 0
        window.document_generation = 0
        window.destroyed = False
        window.close_pending = False
        window.state_cache.load.return_value = DocumentViewState()
        window._capture_position.side_effect = lambda callback: callback()
        window._display_document.side_effect = lambda *args: Viewer._display_document(
            window, *args
        )
        window._monitor_pending_file.side_effect = lambda pending_path: (
            Viewer._monitor_pending_file(window, pending_path)
        )
        document = HTMLDocument("<html></html>", [(1, "Heading", "toc_id_1")])
        window._request_render.side_effect = lambda requested_path, opening: (
            Viewer._render_finished(
                window, requested_path, document, None,
                (window.render_request, window.open_request, opening),
            )
        )
        path = Path("/tmp/markdown document.md")
        directory = Mock()
        monitor = directory.monitor_directory.return_value
        with patch("mark2gtk.viewer.Gio.File.new_for_path", return_value=directory) as new_file:
            Viewer.open_path(window, path)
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
        window.reload_source_id = 0
        window.render_request = 0
        window.open_request = window.displayed_request = 0
        window._schedule_reload.side_effect = lambda: Viewer._schedule_reload(window)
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
        window.open_request = 0
        window.displayed_request = 0
        window.render_request = 0
        window.document_generation = 0
        window.destroyed = False
        window.close_pending = False
        window._capture_position.side_effect = lambda callback: callback()
        document = HTMLDocument("<html>updated</html>", [(1, "Updated", "toc_id_1")])
        window._request_render.side_effect = lambda path, opening: Viewer._render_finished(
            window, path, document, None, (window.render_request, window.open_request, opening),
        )
        result = Viewer._reload_modified_file(window)  # pylint: disable=protected-access

        self.assertFalse(result)
        self.assertEqual(window.reload_source_id, 0)
        window.webview.load_html.assert_called_once_with(
            "<html>updated</html>", window.path.as_uri()
        )
        window.outline.populate.assert_called_once_with([(1, "Updated", "toc_id_1")])

    def test_failed_open_preserves_document(self):
        """Keep the current document when opening another fails."""
        window = Mock()
        window.path = Path("/tmp/existing.md")
        window.open_request = window.displayed_request = window.render_request = 0
        window.destroyed = window.close_pending = window.reload_after_open = False
        window._request_render.side_effect = lambda path, opening: Viewer._render_finished(
            window, path, None, OSError("unreadable"),
            (window.render_request, window.open_request, opening),
        )
        with self.assertLogs("mark2gtk.viewer", level="ERROR"):
            Viewer.open_path(window, Path("/tmp/missing.md"))
        self.assertEqual(window.path, Path("/tmp/existing.md"))
        self.assertEqual(window.displayed_request, window.open_request)
        window.webview.load_html.assert_not_called()
        window.show_error.assert_called_once()

    def test_stale_position_callback_does_not_modify_new_document(self):
        """Ignore an asynchronous scroll result from a previous document."""
        window = Mock()
        window.document_ready = True
        window.path = Path("/tmp/first.md")
        window.document_generation = 1
        window.destroyed = False
        window.document_state = DocumentViewState(reading_position=0.2)
        completed = Mock()

        Viewer._capture_position(window, completed)
        callback = window.webview.evaluate_javascript.call_args.args[-2]
        window.document_generation = 2
        callback(window.webview, Mock(), None)

        self.assertEqual(window.document_state.reading_position, 0.2)
        window._save_current_state.assert_not_called()
        completed.assert_not_called()

    def test_reload_does_not_cancel_a_pending_document_switch(self):
        """Leave a queued document switch untouched by file-monitor reloads."""
        window = Mock()
        window.path = Path("/tmp/current.md")
        window.open_request = 2
        window.displayed_request = 1

        self.assertFalse(Viewer._reload_modified_file(window))

        window._capture_position.assert_not_called()
        window.webview.load_html.assert_not_called()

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
class ViewMenuTests(unittest.TestCase):  # pylint: disable=too-many-public-methods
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
        environment = patch.dict(
            os.environ,
            {"XDG_CONFIG_HOME": directory.name, "XDG_CACHE_HOME": directory.name},
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.settings_file = Path(directory.name) / "mark2view" / "settings.json"
        self.cache_file = Path(directory.name) / "mark2view" / "view-state.json"

    def wait_for(self, predicate):
        """Process GTK and WebKit callbacks until a condition holds."""
        context = GLib.MainContext.default()
        deadline = time.monotonic() + 15
        while not predicate() and time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            time.sleep(0.01)
        self.assertTrue(predicate(), "Timed out waiting for WebKit")

    def run_script(self, window, script, world="mark2view"):
        """Evaluate a script and wait for its actual WebKit result."""
        values = []

        def finished(webview, result, _data):
            try:
                values.append(webview.evaluate_javascript_finish(result))
            except GLib.Error as error:
                values.append(error)

        window.webview.evaluate_javascript(
            script, -1, world, None, None, finished, None
        )
        self.wait_for(lambda: bool(values))
        if isinstance(values[0], GLib.Error):
            raise values[0]
        return values[0]

    def test_worker_keeps_gtk_responsive_and_discards_old_result(self):
        """A blocked render must not block GTK or replace a newer document."""
        first = self.settings_file.parent.parent / "slow.md"
        second = first.with_name("new.md")
        started = threading.Event()
        release = threading.Event()
        processed = []
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        self.addCleanup(release.set)

        def render(path):
            if path == first:
                started.set()
                if not release.wait(10):
                    raise TimeoutError("Test render was not released")
                raise ValueError("Obsolete render failure")
            return render_html("# New document")

        with (
            patch("mark2gtk.render.render_file", side_effect=render),
            patch.object(window, "show_error") as show_error,
            patch.object(window, "_display_document", wraps=window._display_document) as display,
        ):
            window.show_all()
            window.restore_view_settings()
            window.open_path(first)
            self.wait_for(started.is_set)
            GLib.idle_add(lambda: processed.append(True) and False)
            self.wait_for(lambda: bool(processed))
            window.open_path(second)
            release.set()
            self.wait_for(lambda: window.path == second and window.document_ready)
            show_error.assert_not_called()
            self.assertEqual(display.call_count, 1)
            self.assertEqual(display.call_args.args[0], second)

    def test_worker_reports_open_errors_on_gtk_thread(self):
        """Report a failed initial open and reveal the window."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        main_thread = threading.get_ident()
        error_threads = []
        with patch.object(window, "show_error",
            side_effect=lambda *_args: error_threads.append(threading.get_ident()),
        ):
            window.startup_pending = True
            window.open_path(self.settings_file.parent.parent / "missing.md")
            with self.assertLogs("mark2gtk.viewer", level="ERROR"):
                self.wait_for(lambda: bool(error_threads))
        self.assertEqual(error_threads, [main_thread])
        self.assertTrue(window.get_mapped())
        self.assertFalse(window.presentation_pending)
        self.assertFalse(window.document_loading.get_visible())

    def test_change_during_initial_render_is_reloaded(self):
        """Watch the target before rendering so updates are not missed."""
        document = self.settings_file.parent.parent / "changing.md"
        document.write_text("# Old", encoding="utf-8")
        started = threading.Event()
        release = threading.Event()
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        self.addCleanup(release.set)
        calls = []

        def render(path):
            result = render_html(path.read_text(encoding="utf-8"))
            calls.append(result)
            if len(calls) == 1:
                started.set()
                if not release.wait(10):
                    raise TimeoutError("Test render was not released")
            return result

        with patch("mark2gtk.render.render_file", side_effect=render):
            window.show_all()
            window.restore_view_settings()
            window.open_path(document)
            self.wait_for(started.is_set)
            document.write_text("# New", encoding="utf-8")
            self.wait_for(lambda: window.pending_file_changed)
            release.set()
            self.wait_for(
                lambda: len(calls) >= 2 and window.document_ready
                and window.outline.store.get_value(
                    window.outline.store.get_iter_first(), 0
                ) == "New"
            )

    def test_initial_window_is_revealed_only_after_cached_view_is_ready(self):
        """Hide initial geometry and scrolling transitions on composited desktops."""
        if not Gdk.Screen.get_default().is_composited():
            self.skipTest("The desktop does not support transparent windows")
        document = self.settings_file.parent.parent / "startup.md"
        document.with_name("tall.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="1800">'
            '<rect width="100" height="1800" fill="blue"/></svg>',
            encoding="utf-8",
        )
        document.write_text(
            "# Heading\n\n" + "\n\nParagraph\n" * 250
            + "\n\n![Tall image](tall.svg)\n\n" + "\n\nParagraph\n" * 250,
            encoding="utf-8",
        )
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.state_cache.save(
            document,
            DocumentViewState(
                False, 1.2, 0.35, window=WindowState(800, 600, 80, 100, True, False)
            ),
        )
        revealed = []

        def opacity_changed(viewer, _property):
            if Gtk.Widget.get_opacity(viewer) == 1.0:
                revealed.append((
                    viewer.document_ready,
                    bool(viewer.get_window().get_state() & Gdk.WindowState.MAXIMIZED),
                    viewer.document_state.reading_position,
                ))

        window.connect("notify::opacity", opacity_changed)
        window.open_path(document)
        self.assertFalse(window.get_mapped())
        self.assertTrue(window.presentation_pending)
        self.assertEqual(Gtk.Widget.get_opacity(window), 0.0)
        window.show_all()
        window.restore_view_settings()
        self.assertEqual(Gtk.Widget.get_opacity(window), 0.0)
        self.wait_for(lambda: bool(revealed))
        self.assertTrue(revealed[0][0])
        self.assertTrue(revealed[0][1])
        self.assertAlmostEqual(revealed[0][2], 0.35, delta=0.002)
        self.assertEqual(window.presentation_source_id, 0)
        self.assertFalse(window.side_pane.get_visible())
        self.assertAlmostEqual(window.webview.get_zoom_level(), 1.2)
        self.assertTrue(
            self.run_script(
                window,
                "document.querySelector('img').complete && "
                "document.querySelector('img').naturalHeight > 0",
            ).to_boolean()
        )
        self.assertAlmostEqual(
            self.run_script(window, "window.mark2viewPosition()").to_double(),
            0.35, delta=0.002,
        )

    def test_startup_error_reveals_window_and_cancels_hidden_startup(self):
        """Do not leave an invisible window after restoration fails."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        screen = Mock()
        screen.is_composited.return_value = True
        window.startup_pending = True
        with patch.object(window, "get_screen", return_value=screen):
            window._prepare_initial_presentation()
        self.assertEqual(Gtk.Widget.get_opacity(window), 0.0)
        with (
            patch.object(window, "show_error") as show_error,
            self.assertLogs("mark2gtk.viewer", level="ERROR"),
        ):
            window._state_error("Could not restore view.", ValueError("invalid state"))
        self.assertEqual(Gtk.Widget.get_opacity(window), 1.0)
        self.assertFalse(window.presentation_pending)
        self.assertEqual(window.presentation_source_id, 0)
        self.assertTrue(window.get_mapped())
        show_error.assert_called_once_with("Could not restore view.", "invalid state")

    def test_startup_timeout_reveals_an_unfinished_window(self):
        """Bound invisible preparation if WebKit never reports readiness."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        screen = Mock()
        screen.is_composited.return_value = True
        with (
            patch.object(window, "get_screen", return_value=screen),
            patch("mark2gtk.viewer.GLib.timeout_add_seconds", return_value=42) as timeout,
            patch("mark2gtk.viewer.GLib.source_remove"),
        ):
            window._prepare_initial_presentation()
            callback = timeout.call_args.args[1]
            with self.assertLogs("mark2gtk.viewer", level="WARNING"):
                self.assertFalse(callback())
        self.assertFalse(window.document_ready)
        self.assertFalse(window.presentation_pending)
        self.assertEqual(Gtk.Widget.get_opacity(window), 1.0)
        self.assertEqual(window.presentation_source_id, 0)

    def test_document_is_covered_until_saved_position_is_restored(self):
        """Cover the WebView while opening and switching documents."""
        first = self.settings_file.parent.parent / "first.md"
        second = first.with_name("second.md")
        for document in (first, second):
            document.write_text("# Heading\n\n" + "\n\nParagraph\n" * 500, encoding="utf-8")
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.state_cache.save(first, DocumentViewState(reading_position=0.35))
        window.state_cache.save(second, DocumentViewState(reading_position=0.65))
        screen = Mock()
        screen.is_composited.return_value = False

        with patch.object(window, "get_screen", return_value=screen):
            window.open_path(first)
        self.assertTrue(window.document_loading.get_visible())
        window.show_all()
        window.restore_view_settings()
        self.assertTrue(window.document_loading.get_visible())
        self.wait_for(lambda: window.document_ready)
        self.assertFalse(window.document_loading.get_visible())
        self.assertAlmostEqual(
            self.run_script(window, "window.mark2viewPosition()").to_double(),
            0.35, delta=0.002,
        )

        window.open_path(second)
        self.wait_for(lambda: window.path == second)
        self.assertTrue(window.document_loading.get_visible())
        self.wait_for(lambda: window.document_ready)
        self.assertFalse(window.document_loading.get_visible())
        self.assertEqual(window.document_presentation_source_id, 0)
        self.assertAlmostEqual(
            self.run_script(window, "window.mark2viewPosition()").to_double(),
            0.65, delta=0.002,
        )

    def test_document_loading_timeout_and_error_reveal_webview(self):
        """Do not leave the document covered after a timeout or error."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        with (
            patch("mark2gtk.viewer.GLib.timeout_add_seconds", return_value=42) as timeout,
            patch("mark2gtk.viewer.GLib.source_remove"),
        ):
            window._prepare_document_presentation()
            self.assertTrue(window.document_loading.get_visible())
            callback = timeout.call_args.args[1]
            with self.assertLogs("mark2gtk.viewer", level="WARNING"):
                self.assertFalse(callback())
            self.assertFalse(window.document_loading.get_visible())
            self.assertEqual(window.document_presentation_source_id, 0)

            window._prepare_document_presentation()
            with (
                patch.object(window, "show_error") as show_error,
                self.assertLogs("mark2gtk.viewer", level="ERROR"),
            ):
                window._state_error("Could not restore view.", ValueError("invalid state"))
            self.assertFalse(window.document_loading.get_visible())
            self.assertEqual(window.document_presentation_source_id, 0)
            show_error.assert_called_once_with("Could not restore view.", "invalid state")

    def test_document_cache_restores_and_flushes_on_switch_and_close(self):
        """Restore real scrolling and isolate view state between documents."""
        first = self.settings_file.parent.parent / "first.md"
        second = first.with_name("second.md")
        first.write_text(
            "# Heading\n\n<script>window.documentScriptRan = true;</script>\n\n"
            + "\n\nParagraph\n" * 250
            + "\n\n## Middle\n\n"
            + "\n\nParagraph\n" * 250,
            encoding="utf-8",
        )
        second.write_text("# Short document", encoding="utf-8")
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.state_cache.save(first, DocumentViewState(False, 1.2, 0.35))
        window.show_all()
        window.restore_view_settings()
        window.open_path(first)
        self.wait_for(lambda: window.document_ready)
        self.assertFalse(window.side_pane.get_visible())
        self.assertFalse(window.side_pane_button.get_active())
        self.assertAlmostEqual(window.webview.get_zoom_level(), 1.2)
        self.assertAlmostEqual(
            self.run_script(window, "window.mark2viewPosition()").to_double(),
            0.35, delta=0.002,
        )
        self.assertFalse(window.webview.get_settings().get_enable_javascript())
        with self.assertRaises(GLib.Error):
            self.run_script(window, "typeof window.documentScriptRan", None)

        generation = window.document_generation
        window.outline.view.emit(
            "row-activated", Gtk.TreePath.new_from_indices([0, 0]),
            window.outline.view.get_column(0),
        )
        self.assertTrue(
            0.45 < self.run_script(window, "window.mark2viewPosition()").to_double() < 0.6
        )
        self.assertEqual(window.document_generation, generation)

        window.side_pane_button.set_active(True)
        self.assertTrue(window.side_pane_item.get_active())
        window.webview.set_zoom_level(1.5)
        self.run_script(
            window,
            "window.scrollTo(0, 0.6 * "
            "(document.scrollingElement.scrollHeight - innerHeight))",
        )
        window.open_path(second)
        self.wait_for(lambda: window.path == second and window.document_ready)
        state = window.state_cache.load(first)
        self.assertTrue(state.side_pane)
        self.assertAlmostEqual(state.zoom, 1.5)
        self.assertAlmostEqual(state.reading_position, 0.6, delta=0.002)
        self.assertEqual(
            replace(window.document_state, window=WindowState()), DocumentViewState()
        )

        window.side_pane_item.set_active(False)
        self.assertFalse(window.side_pane_button.get_active())
        window.webview.set_zoom_level(0.8)
        window.close()
        self.wait_for(lambda: window.destroyed)
        self.assertEqual(
            replace(window.state_cache.load(second), window=WindowState()),
            DocumentViewState(False, 0.8, 0.0),
        )
        self.assertEqual(
            json.loads(self.settings_file.read_text(encoding="utf-8"))["recent_files"],
            [str(second.resolve()), str(first.resolve())],
        )

        restored = Viewer(self.app)
        self.addCleanup(restored.destroy)
        restored.show_all()
        restored.restore_view_settings()
        restored.open_path(first)
        self.wait_for(lambda: restored.document_ready)
        self.assertAlmostEqual(
            self.run_script(restored, "window.mark2viewPosition()").to_double(),
            0.6, delta=0.002,
        )
        self.assertAlmostEqual(restored.webview.get_zoom_level(), 1.5)

    def test_scrolling_is_debounced_and_reload_preserves_position(self):
        """Persist actual scrolling without a close and retain it on reload."""
        document = self.settings_file.parent.parent / "long.md"
        document.write_text("# Heading\n\n" + "\n\nParagraph\n" * 500, encoding="utf-8")
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.show_all()
        window.restore_view_settings()
        window.open_path(document)
        self.wait_for(lambda: window.document_ready)
        self.run_script(
            window,
            "window.scrollTo(0, 0.55 * "
            "(document.scrollingElement.scrollHeight - innerHeight))",
        )
        self.wait_for(
            lambda: self.cache_file.exists()
            and abs(window.state_cache.load(document).reading_position - 0.55) < 0.002
        )
        generation = window.document_generation
        self.assertFalse(window._reload_modified_file())
        self.wait_for(lambda: window.document_generation > generation)
        self.assertTrue(window.document_loading.get_visible())
        self.wait_for(
            lambda: window.document_generation > generation and window.document_ready
        )
        self.assertFalse(window.document_loading.get_visible())
        self.assertAlmostEqual(
            self.run_script(window, "window.mark2viewPosition()").to_double(),
            0.55, delta=0.002,
        )

    def test_outline_expansion_selection_and_scroll_survive_reopening(self):
        """Restore nested expansion, selection, pane width, and outline scroll."""
        document = self.settings_file.parent.parent / "outline.md"
        document.write_text(
            "# Root\n\n## Branch\n\n"
            + "\n\n".join(f"### Leaf {index}" for index in range(100)),
            encoding="utf-8",
        )
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.show_all()
        window.restore_view_settings()
        window.open_path(document)
        self.wait_for(lambda: window.document_ready)
        window.content.set_position(320)
        window.outline.view.expand_row(Gtk.TreePath.new_from_string("0"), False)
        window.outline.view.expand_row(Gtk.TreePath.new_from_string("0:0"), False)
        window.outline.view.get_selection().select_path(
            Gtk.TreePath.new_from_string("0:0:60")
        )
        adjustment = window.outline.scroll.get_vadjustment()
        self.wait_for(lambda: adjustment.get_upper() > adjustment.get_page_size())
        adjustment.set_value(
            0.6 * (adjustment.get_upper() - adjustment.get_page_size())
        )
        window.close()
        self.wait_for(lambda: window.destroyed)
        saved = window.state_cache.load(document)
        self.assertEqual(len(saved.outline.expanded), 2)
        self.assertIsNotNone(saved.outline.selected)
        self.assertAlmostEqual(saved.outline.scroll, 0.6, delta=0.01)
        self.assertEqual(saved.pane_width, 320)

        restored = Viewer(self.app)
        self.addCleanup(restored.destroy)
        restored.show_all()
        restored.restore_view_settings()
        restored.open_path(document)
        self.wait_for(lambda: restored.document_ready)
        self.assertTrue(restored.outline.view.row_expanded(Gtk.TreePath.new_from_string("0")))
        self.assertTrue(
            restored.outline.view.row_expanded(Gtk.TreePath.new_from_string("0:0"))
        )
        model, tree_iter = restored.outline.view.get_selection().get_selected()
        self.assertEqual(model.get_value(tree_iter, 2), saved.outline.selected)
        self.assertEqual(restored.content.get_position(), 320)
        restored.outline.capture()
        self.assertAlmostEqual(restored.document_state.outline.scroll, 0.6, delta=0.01)

    def test_outline_keys_survive_insertions_and_ignore_removed_headings(self):
        """Restore by heading ancestry rather than shifting row paths or IDs."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.path = Path("/tmp/outline.md")
        headings = [(1, "Root", "a"), (2, "Branch", "b"), (3, "Leaf", "c")]
        window.outline.populate(headings)
        window.outline.view.expand_row(Gtk.TreePath.new_from_string("0"), False)
        window.outline.view.expand_row(Gtk.TreePath.new_from_string("0:0"), False)
        window.outline.view.get_selection().select_path(
            Gtk.TreePath.new_from_string("0:0:0")
        )
        saved = replace(window.document_state.outline)
        window.outline.populate([(1, "Preface", "new")] + headings)
        self.assertTrue(window.outline.view.row_expanded(Gtk.TreePath.new_from_string("1")))
        model, tree_iter = window.outline.view.get_selection().get_selected()
        self.assertEqual(model.get_path(tree_iter).to_string(), "1:0:0")
        self.assertEqual(model.get_value(tree_iter, 2), saved.selected)
        window.outline.populate([(1, "Root", "a")])
        self.assertIsNone(window.outline.view.get_selection().get_selected()[1])
        window.outline.capture()
        self.assertIsNone(window.document_state.outline.selected)
        self.assertEqual(window.document_state.outline.expanded, [])
        window.path = None

    def test_window_geometry_and_modes_are_per_document(self):
        """Keep normal geometry beneath maximized/fullscreen and restore it."""
        first = self.settings_file.parent.parent / "window.md"
        second = first.with_name("other-window.md")
        first.write_text("# First", encoding="utf-8")
        second.write_text("# Second", encoding="utf-8")
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.show_all()
        window.restore_view_settings()
        window.open_path(first)
        self.wait_for(lambda: window.document_ready)
        window.resize(800, 600)
        window.move(80, 100)
        self.wait_for(lambda: window.get_size() == (800, 600))
        self.wait_for(lambda: window.get_position() == (80, 100))
        window.maximize()
        self.wait_for(lambda: bool(window.get_window().get_state() & Gdk.WindowState.MAXIMIZED))
        window.fullscreen()
        self.wait_for(lambda: bool(window.get_window().get_state() & Gdk.WindowState.FULLSCREEN))
        window.close()
        self.wait_for(lambda: window.destroyed)
        saved = window.state_cache.load(first).window
        self.assertEqual((saved.width, saved.height, saved.x, saved.y), (800, 600, 80, 100))
        self.assertTrue(saved.maximized)
        self.assertTrue(saved.fullscreen)

        restored = Viewer(self.app)
        self.addCleanup(restored.destroy)
        restored.show_all()
        restored.restore_view_settings()
        restored.open_path(first)
        self.wait_for(lambda: restored.document_ready)
        self.assertTrue(restored.get_window().get_state() & Gdk.WindowState.FULLSCREEN)
        self.assertTrue(restored.get_window().get_state() & Gdk.WindowState.MAXIMIZED)
        self.assertTrue(restored.fullscreen_item.get_active())
        restored.unfullscreen()
        restored.unmaximize()
        self.wait_for(lambda: restored.get_size() == (800, 600))
        self.wait_for(lambda: restored.get_position() == (80, 100))
        restored.open_path(second)
        self.wait_for(lambda: restored.path == second and restored.document_ready)
        self.assertEqual(restored.get_size(), (900, 700))
        self.assertFalse(restored.get_window().get_state() & Gdk.WindowState.FULLSCREEN)
        self.assertFalse(restored.get_window().get_state() & Gdk.WindowState.MAXIMIZED)

    def test_startup_document_maps_with_saved_window_size(self):
        """Do not map a file-launch window at its default size before restoring it."""
        document = self.settings_file.parent.parent / "startup-window.md"
        document.write_text("# Startup", encoding="utf-8")
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.state_cache.save(
            document, DocumentViewState(window=WindowState(700, 500, maximized=True))
        )
        mapped_states = []

        def on_map(*_args):
            mapped_states.append((window.get_size(), window.get_window().get_state()))

        window.connect("map-event", on_map)
        window.startup_pending = True

        window.open_path(document)

        self.assertFalse(window.get_mapped())
        self.wait_for(
            lambda: window.get_window() is not None
            and bool(window.get_window().get_state() & Gdk.WindowState.MAXIMIZED)
        )
        self.assertNotEqual(mapped_states[0][0], (900, 700))
        self.assertTrue(mapped_states[0][1] & Gdk.WindowState.MAXIMIZED)
        self.assertFalse(window.startup_pending)

    def test_saved_offscreen_geometry_is_constrained_to_current_monitor(self):
        """Recover a reachable window when an old monitor is unavailable."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.show_all()
        window.document_state.window = WindowState(10000, 10000, -100000, -100000)
        configured = window.window_configure_time
        window._apply_normal_geometry()
        monitor = window.get_display().get_monitor_at_point(-100000, -100000)
        area = monitor.get_workarea()
        self.wait_for(lambda: window.window_configure_time > configured)
        self.assertLessEqual(window.get_size().width, area.width)
        self.wait_for(
            lambda: window.get_position().root_x >= area.x
            and window.get_position().root_y >= area.y
        )
        self.assertLessEqual(window.get_size().height, area.height)

    def test_view_menu_and_shortcuts(self):
        """Show the requested entries and keep shortcuts available when hidden."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.menu_bar.show_all()

        menu = window.menu_bar.get_children()[2].get_submenu()
        items = menu.get_children()
        self.assertEqual(
            [item.get_label() for item in items],
            ["Menubar", "Toolbar", "Side Pane", "", "Fullscreen", "",
             "Zoom in", "Zoom out", "Original size"],
        )
        self.assertTrue(items[1].get_sensitive())
        self.assertTrue(items[2].get_sensitive())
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

        file_menu = window.menu_bar.get_children()[0].get_submenu()
        self.assertEqual(
            [item.get_label() for item in file_menu.get_children()],
            ["Open", "", "Recents", "", "Quit"],
        )

    def test_find_menu_shortcuts_and_bottom_search_bar(self):
        """Expose document search in Edit and place its bar below the WebView."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.menu_bar.show_all()

        self.assertEqual(
            [item.get_label() for item in window.menu_bar.get_children()],
            ["File", "Edit", "View"],
        )
        edit_menu = window.menu_bar.get_children()[1].get_submenu()
        self.assertEqual(
            [item.get_label() for item in edit_menu.get_children()],
            ["Find…", "Find Next", "Find Previous"],
        )
        self.assertEqual(
            [item.get_child().get_accel() for item in edit_menu.get_children()],
            [
                (Gdk.KEY_f, Gdk.ModifierType.CONTROL_MASK),
                (Gdk.KEY_g, Gdk.ModifierType.CONTROL_MASK),
                (
                    Gdk.KEY_g,
                    Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK,
                ),
            ],
        )

        document_pane = window.content.get_child2()
        self.assertIs(window.search.find_bar.get_parent(), document_pane)
        self.assertIs(document_pane.get_children()[-1], window.search.find_bar)
        self.assertFalse(window.search.find_bar.get_visible())
        self.assertEqual(
            window.search.find_next_button.get_size_request(),
            window.search.find_previous_button.get_size_request(),
        )
        self.assertIsNone(window.search.find_close_button.get_label())
        self.assertEqual(
            window.search.find_close_button.get_image().get_icon_name()[0],
            "xsi-window-close-symbolic",
        )

        window.document_loaded = True
        window.search.update_actions()
        self.assertTrue(
            Gtk.accel_groups_activate(
                window, Gdk.KEY_f, Gdk.ModifierType.CONTROL_MASK
            )
        )
        self.assertTrue(window.search.find_bar.get_visible())
        self.assertTrue(window.search.find_entry.get_visible())
        window.show_all()
        self.assertFalse(window.search.find_regex_button.get_visible())
        self.assertFalse(window.search.find_whole_word_button.get_visible())
        self.assertTrue(window.search.find_case_button.get_visible())
        self.assertTrue(window.search.find_wrap_button.get_visible())

    def test_find_searches_case_insensitively_and_updates_status(self):
        """Search current text, expose result navigation, and clear on close."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.document_loaded = True
        controller = Mock()
        window.search.find_controller = controller
        self.assertFalse(window.search.find_regex_button.get_active())
        self.assertFalse(window.search.find_case_button.get_active())
        self.assertFalse(window.search.find_whole_word_button.get_active())
        self.assertTrue(window.search.find_wrap_button.get_active())
        self.assertEqual(
            window.search.find_regex_button.get_image().get_icon_name()[0],
            "xsi-use-regex-symbolic",
        )
        self.assertEqual(
            window.search.find_case_button.get_image().get_icon_name()[0],
            "xsi-text-case-symbolic",
        )
        self.assertEqual(
            window.search.find_whole_word_button.get_image().get_icon_name()[0],
            "xsi-search-entire-word-symbolic",
        )
        self.assertEqual(
            window.search.find_wrap_button.get_image().get_icon_name()[0],
            "xsi-search-wrap-symbolic",
        )
        window.search.find_entry.set_text("Needle")
        controller.search_finish.assert_not_called()
        window.search.search_document()

        controller.search.assert_called_once_with(
            "Needle",
            WebKit2.FindOptions.CASE_INSENSITIVE | WebKit2.FindOptions.WRAP_AROUND,
            1000,
        )
        window.search._on_find_found(controller, 26)
        self.assertEqual(window.search.find_status.get_text(), "1 of 26")
        self.assertTrue(window.search.find_next_item.get_sensitive())
        self.assertTrue(window.search.find_previous_item.get_sensitive())
        window.search.find_next_item.activate()
        self.assertEqual(window.search.find_status.get_text(), "1 of 26")
        window.search._on_find_found(controller, 1)
        self.assertEqual(window.search.find_status.get_text(), "2 of 26")
        window.search.find_previous_item.activate()
        window.search._on_find_found(controller, 1)
        self.assertEqual(window.search.find_status.get_text(), "1 of 26")
        controller.search_next.assert_called_once_with()
        controller.search_previous.assert_called_once_with()
        self.assertEqual(window.search.find_history, ["Needle"])

        window.search._on_find_failed(controller)
        self.assertEqual(window.search.find_status.get_text(), "0 of 0")
        self.assertTrue(
            window.search._on_find_key_press(
                window.search.find_entry, Mock(keyval=Gdk.KEY_Escape)
            )
        )
        self.assertFalse(window.search.find_bar.get_visible())
        self.assertEqual(window.search.find_entry.get_text(), "")
        controller.search_finish.assert_called()

    def test_find_options_affect_search_and_validate_python_regex(self):
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.document_loaded = True
        controller = Mock()
        window.search.find_controller = controller
        window.search.find_entry.set_text("Needle")

        window.search.find_case_button.set_active(True)
        window.search.find_whole_word_button.set_active(True)
        window.search.find_wrap_button.set_active(False)
        window.search.search_document()
        controller.search.assert_called_with(
            "Needle",
            WebKit2.FindOptions.AT_WORD_STARTS,
            1000,
        )

        window.search.find_regex_button.set_active(True)
        window.search.find_entry.set_text("[")
        window.search.find_search_pending = False
        window.search.search_document()
        self.assertEqual(window.search.find_status.get_text(), "Invalid regular expression")

    def test_find_controller_finds_rendered_document_text(self):
        """Search case-insensitively in the rendered open document."""
        document = self.settings_file.parent.parent / "search.md"
        document.write_text("Needle here. Another NEEDLE here.", encoding="utf-8")
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.show_all()
        window.restore_view_settings()
        window.open_path(document)
        self.wait_for(lambda: window.document_ready)

        found_events = []
        window.search.find_controller.connect(
            "found-text", lambda *_args: found_events.append(True)
        )
        window.search.show()
        window.search.find_entry.set_text("needle")
        self.wait_for(
            lambda: window.search.find_status.get_text() == "1 of 2" and found_events
        )

        found_events.clear()
        window.search.next()
        self.wait_for(lambda: found_events)
        self.assertEqual(window.search.find_status.get_text(), "2 of 2")
        found_events.clear()
        window.search.next()
        self.wait_for(lambda: found_events)
        self.assertEqual(window.search.find_status.get_text(), "1 of 2")
        found_events.clear()
        window.search.previous()
        self.wait_for(lambda: found_events)
        self.assertEqual(window.search.find_status.get_text(), "2 of 2")

        window.search.close()
        self.assertEqual(window.search.find_history, ["needle"])
        window.search.show()
        window.search.find_combo.set_active(0)
        self.wait_for(lambda: window.search.find_status.get_text() == "1 of 2")

    def test_find_survives_reload_and_closes_on_document_switch(self):
        """Retain a query on reload, but close it when opening another document."""
        document = self.settings_file.parent.parent / "search-reload.md"
        other = document.with_name("search-other.md")
        document.write_text("Needle and needle", encoding="utf-8")
        other.write_text("Other document", encoding="utf-8")
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.show_all()
        window.restore_view_settings()
        window.open_path(document)
        self.wait_for(lambda: window.document_ready)
        window.search.show()
        window.search.find_entry.set_text("needle")
        self.wait_for(lambda: window.search.find_status.get_text() == "1 of 2")

        generation = window.document_generation
        window._reload_modified_file()
        self.wait_for(
            lambda: window.document_generation > generation
            and window.document_ready
            and window.search.find_status.get_text() == "1 of 2"
        )
        self.assertTrue(window.search.find_bar.get_visible())
        window.open_path(other)
        self.wait_for(lambda: window.path == other and window.document_ready)
        self.assertFalse(window.search.find_bar.get_visible())
        self.assertEqual(window.search.find_entry.get_text(), "")
        self.assertEqual(window.search.find_history, ["needle"])

    def test_recents_menu_lists_paths_and_opens_selected_file(self):
        """Show recent basenames with full-path tooltips and open a selection."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        paths = [Path("/tmp/first/document.md"), Path("/tmp/second/document.md")]
        window.recent_files = paths
        window._refresh_recents_menu()

        items = window.recents_menu.get_children()
        self.assertEqual([item.get_label() for item in items], ["document.md"] * 2)
        self.assertEqual(
            [item.get_tooltip_text() for item in items], [str(path) for path in paths]
        )
        with patch.object(window, "open_path") as open_path:
            items[1].activate()
        open_path.assert_called_once_with(paths[1])

    def test_zoom_toolbar_and_visibility(self):
        """Keep right-aligned toolbar buttons linked to the zoom actions."""
        window = Viewer(self.app)
        self.addCleanup(window.destroy)
        window.menu_bar.show_all()
        window.toolbar.show_all()

        self.assertEqual(window.toolbar.get_icon_size(), Gtk.IconSize.MENU)
        items = [window.toolbar.get_nth_item(i) for i in range(window.toolbar.get_n_items())]
        self.assertEqual(len(items), 5)
        self.assertEqual(items[0].get_label(), "Side Pane")
        self.assertTrue(items[1].get_expand())
        self.assertFalse(items[1].get_draw())
        self.assertEqual(
            [item.get_label() for item in items[2:]],
            ["Zoom out", "Zoom in", "Original size"],
        )
        menu = window.menu_bar.get_children()[2].get_submenu()
        menu_items = menu.get_children()
        for button, menu_item in zip(items[2:], (menu_items[7], menu_items[6], menu_items[8])):
            self.assertEqual(
                button.get_icon_widget().get_icon_name()[0],
                menu_item.get_image().get_icon_name()[0],
            )
        items[2].emit("clicked")
        self.assertAlmostEqual(window.webview.get_zoom_level(), 1 / 1.2)
        items[3].emit("clicked")
        self.assertAlmostEqual(window.webview.get_zoom_level(), 1.0)
        window.webview.set_zoom_level(2.0)
        items[4].emit("clicked")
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
        menu = window.menu_bar.get_children()[2].get_submenu()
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
        menu = restored.menu_bar.get_children()[2].get_submenu()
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
        menu = restored.menu_bar.get_children()[2].get_submenu()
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
        menu = window.menu_bar.get_children()[2].get_submenu()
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
