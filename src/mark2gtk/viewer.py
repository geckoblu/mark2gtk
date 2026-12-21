"""GTK 3 Markdown viewer."""

import argparse
import logging
import sys
from pathlib import Path
from urllib.parse import urldefrag

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2  # pylint: disable=wrong-import-position

from mark2gtk.render import render_file  # pylint: disable=wrong-import-position
from mark2gtk.settings import Settings, ViewSetting, settings_path  # pylint: disable=wrong-import-position

LOG = logging.getLogger(__name__)

ZOOM_IN_ICONS = ("xsi-zoom-in-symbolic", "zoom-in-symbolic", "zoom-in")
ZOOM_OUT_ICONS = ("xsi-zoom-out-symbolic", "zoom-out-symbolic", "zoom-out")
ZOOM_ORIGINAL_ICONS = (
    "xsi-zoom-original-symbolic",
    "zoom-original-symbolic",
    "zoom-original",
)


def application_icon(window: Gtk.Window) -> bool:
    """Set the mark2viewer application icon when the SVG is available."""
    icon_paths = (
        Path(__file__).resolve().parents[2] / "assets" / "mark2viewer.svg",
        Path(sys.prefix)
        / "share"
        / "icons"
        / "hicolor"
        / "scalable"
        / "apps"
        / "mark2viewer.svg",
    )
    for icon_path in icon_paths:
        if icon_path.is_file():
            window.set_icon_from_file(str(icon_path))
            return True
    LOG.warning("Application icon not found")
    return False


def menu_icon(screen, *names: str) -> Gtk.Image:
    """Create a menu image using the first available icon name."""
    theme = Gtk.IconTheme.get_for_screen(screen)
    image = Gtk.Image()

    def update_icon(icon_theme: Gtk.IconTheme) -> None:
        for name in names:
            if icon_theme.has_icon(name):
                image.set_from_icon_name(name, Gtk.IconSize.MENU)
                return
        LOG.warning("No menu icon found for %s", ", ".join(names))
        image.set_from_icon_name(names[-1], Gtk.IconSize.MENU)

    update_icon(theme)
    handler_id = theme.connect("changed", update_icon)
    image.connect("destroy", lambda _image: theme.disconnect(handler_id))
    return image


class Viewer(Gtk.ApplicationWindow):  # pylint: disable=too-many-instance-attributes
    """Display Markdown documents rendered by mark2."""

    def __init__(self, application: Gtk.Application):
        super().__init__(application=application, title="mark2view")
        application_icon(self)
        self.set_default_size(900, 700)
        self.path = None
        self.file_monitor = None
        self.reload_source_id = 0
        self.settings = Settings(settings_path())
        self.settings_error = None
        try:
            self.view_settings = self.settings.load_view()
        except (OSError, ValueError) as error:
            LOG.exception("Could not load view settings")
            self.view_settings = {"menubar": True, "toolbar": True}
            self.settings_error = str(error)

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(layout)

        self.menu_bar = Gtk.MenuBar()
        self.toolbar = Gtk.Toolbar()
        self.toolbar.set_style(Gtk.ToolbarStyle.ICONS)
        self.toolbar.set_icon_size(Gtk.IconSize.MENU)
        file_item = Gtk.MenuItem(label="File")
        file_menu = Gtk.Menu()

        open_item = Gtk.ImageMenuItem(label="Open")
        open_item.set_image(
            menu_icon(
                self.get_screen(),
                "xsi-document-open-symbolic",
                "document-open-symbolic",
                "document-open",
            )
        )
        open_item.set_always_show_image(True)
        open_item.connect("activate", self.on_open)
        file_menu.append(open_item)
        file_menu.append(Gtk.SeparatorMenuItem())

        quit_item = Gtk.ImageMenuItem(label="Quit")
        quit_item.set_image(
            menu_icon(
                self.get_screen(),
                "xsi-exit-symbolic",
                "application-exit-symbolic",
                "application-exit",
            )
        )
        quit_item.set_always_show_image(True)
        quit_item.connect("activate", self.on_quit)
        file_menu.append(quit_item)

        file_item.set_submenu(file_menu)
        self.menu_bar.append(file_item)
        self.add_view_menu()
        layout.pack_start(self.menu_bar, False, False, 0)

        self.add_zoom_toolbar()
        layout.pack_start(self.toolbar, False, False, 0)

        self.webview = WebKit2.WebView()
        self.webview.get_settings().set_enable_javascript(False)
        self.webview.connect("decide-policy", self.on_decide_policy)
        layout.pack_start(self.webview, True, True, 0)

    def add_view_menu(self) -> None:
        """Create view controls and window-wide keyboard shortcuts."""
        view_item = Gtk.MenuItem(label="View")
        view_menu = Gtk.Menu()
        view_item.set_submenu(view_menu)
        self.menu_bar.append(view_item)

        shortcuts = Gtk.AccelGroup()
        self.add_accel_group(shortcuts)

        def add_shortcut(item: Gtk.MenuItem, shortcut: str, display: bool = True) -> None:
            key, modifiers = Gtk.accelerator_parse(shortcut)

            def activate(_group, _window, _key, _modifiers) -> bool:
                item.activate()
                return True

            shortcuts.connect(key, modifiers, Gtk.AccelFlags.VISIBLE, activate)
            if display:
                item.get_child().set_accel(key, modifiers)

        menubar_item = Gtk.CheckMenuItem(label="Menubar")
        menubar_item.set_active(self.view_settings["menubar"])
        menubar_item.connect("toggled", self.on_visibility_toggled, "menubar")
        view_menu.append(menubar_item)
        add_shortcut(menubar_item, "<Primary><Shift>m")

        toolbar_item = Gtk.CheckMenuItem(label="Toolbar")
        toolbar_item.set_active(self.view_settings["toolbar"])
        toolbar_item.connect("toggled", self.on_visibility_toggled, "toolbar")
        view_menu.append(toolbar_item)
        add_shortcut(toolbar_item, "<Primary><Shift>t")

        side_pane_item = Gtk.CheckMenuItem(label="Side Pane")
        side_pane_item.set_sensitive(False)
        view_menu.append(side_pane_item)

        view_menu.append(Gtk.SeparatorMenuItem())
        self.fullscreen_item = Gtk.CheckMenuItem(label="Fullscreen")
        self.fullscreen_handler_id = self.fullscreen_item.connect(
            "toggled", self.on_fullscreen_toggled
        )
        self.connect("window-state-event", self.on_window_state)
        view_menu.append(self.fullscreen_item)
        add_shortcut(self.fullscreen_item, "F11")

        view_menu.append(Gtk.SeparatorMenuItem())
        for label, icons, factor, shortcut in (
            (
                "Zoom in",
                ZOOM_IN_ICONS,
                1.2,
                "<Primary>plus",
            ),
            (
                "Zoom out",
                ZOOM_OUT_ICONS,
                1 / 1.2,
                "<Primary>minus",
            ),
        ):
            item = Gtk.ImageMenuItem(label=label)
            item.set_image(menu_icon(self.get_screen(), *icons))
            item.set_always_show_image(True)
            item.connect("activate", self.on_zoom, factor)
            view_menu.append(item)
            add_shortcut(item, shortcut)
            if factor > 1:
                add_shortcut(item, "<Primary>equal", display=False)

        original_size = Gtk.ImageMenuItem(label="Original size")
        original_size.set_image(menu_icon(self.get_screen(), *ZOOM_ORIGINAL_ICONS))
        original_size.set_always_show_image(True)
        original_size.connect("activate", self.on_original_size)
        view_menu.append(original_size)
        add_shortcut(original_size, "<Primary>0")

    def add_zoom_toolbar(self) -> None:
        """Add right-aligned zoom controls to the toolbar."""
        spacer = Gtk.SeparatorToolItem()
        spacer.set_draw(False)
        spacer.set_expand(True)
        self.toolbar.insert(spacer, -1)

        for label, icons, factor in (
            ("Zoom out", ZOOM_OUT_ICONS, 1 / 1.2),
            ("Zoom in", ZOOM_IN_ICONS, 1.2),
            ("Original size", ZOOM_ORIGINAL_ICONS, None),
        ):
            button = Gtk.ToolButton.new(menu_icon(self.get_screen(), *icons), label)
            button.set_tooltip_text(label)
            if factor is None:
                button.connect("clicked", self.on_original_size)
            else:
                button.connect("clicked", self.on_zoom, factor)
            self.toolbar.insert(button, -1)

    def restore_view_settings(self) -> None:
        """Apply saved visibility after showing the window."""
        self.menu_bar.set_visible(self.view_settings["menubar"])
        self.toolbar.set_visible(self.view_settings["toolbar"])
        if self.settings_error is not None:
            self.show_error("Could not load view settings.", self.settings_error)

    def on_visibility_toggled(self, item: Gtk.CheckMenuItem, name: ViewSetting) -> None:
        """Update and persist the visibility of the selected bar."""
        visible = item.get_active()
        self.view_settings[name] = visible
        widget = self.menu_bar if name == "menubar" else self.toolbar
        widget.set_visible(visible)
        try:
            self.settings.save_view(name, visible)
        except (OSError, ValueError) as error:
            LOG.exception("Could not save view settings")
            self.show_error("Could not save view settings.", str(error))

    def on_fullscreen_toggled(self, item: Gtk.CheckMenuItem) -> None:
        """Enter or leave fullscreen."""
        if item.get_active():
            self.fullscreen()
        else:
            self.unfullscreen()

    def on_window_state(self, _window, event) -> bool:
        """Reflect window-manager fullscreen changes in the menu."""
        if event.changed_mask & Gdk.WindowState.FULLSCREEN:
            active = bool(event.new_window_state & Gdk.WindowState.FULLSCREEN)
            self.fullscreen_item.handler_block(self.fullscreen_handler_id)
            self.fullscreen_item.set_active(active)
            self.fullscreen_item.handler_unblock(self.fullscreen_handler_id)
        return False

    def on_zoom(self, _item: Gtk.Widget, factor: float) -> None:
        """Adjust the document zoom within usable bounds."""
        zoom = self.webview.get_zoom_level() * factor
        self.webview.set_zoom_level(max(0.25, min(5.0, zoom)))

    def on_original_size(self, _item: Gtk.Widget) -> None:
        """Restore the document's default zoom."""
        self.webview.set_zoom_level(1.0)

    def show_error(self, message: str, detail: str) -> None:
        """Display an error message and its details."""
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=message,
        )
        dialog.format_secondary_text(detail)
        dialog.run()
        dialog.destroy()

    def open_path(self, path: Path) -> None:
        """Open and monitor a Markdown document."""
        # Rendering plugins can raise arbitrary exceptions; report them to the user.
        try:
            path = path.expanduser().resolve()
            html = render_file(path)
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.exception("Could not open %s", path)
            self.show_error("Could not open the Markdown document.", str(error))
            return

        self._stop_watching()
        self.path = path
        self.set_title(f"{path.name} - mark2view")
        try:
            directory = Gio.File.new_for_path(str(path.parent))
            self.file_monitor = directory.monitor_directory(
                Gio.FileMonitorFlags.WATCH_MOVES, None
            )
            self.file_monitor.connect("changed", self.on_file_changed)
        except GLib.Error as error:
            LOG.exception("Could not monitor %s", path)
            self.show_error("Could not monitor the Markdown document.", str(error))
        self.webview.load_html(html, path.as_uri())

    def _stop_watching(self) -> None:
        if self.file_monitor is not None:
            self.file_monitor.cancel()
            self.file_monitor = None
        if self.reload_source_id:
            GLib.source_remove(self.reload_source_id)
            self.reload_source_id = 0

    def on_file_changed(self, _monitor, file, other_file, _event_type) -> None:
        """Schedule a reload when the current document changes."""
        if self.path is None:
            return
        changed_paths = {file.get_path()}
        if other_file is not None:
            changed_paths.add(other_file.get_path())
        if str(self.path) not in changed_paths:
            return

        if self.reload_source_id:
            GLib.source_remove(self.reload_source_id)
        self.reload_source_id = GLib.timeout_add(150, self._reload_modified_file)

    def _reload_modified_file(self) -> bool:
        self.reload_source_id = 0
        if self.path is None:
            return False
        # Keep automatic reload failures visible without terminating the viewer.
        try:
            html = render_file(self.path)
        except Exception as error:  # pylint: disable=broad-exception-caught
            LOG.exception("Could not reload %s", self.path)
            self.show_error("Could not reload the Markdown document.", str(error))
            return False
        self.webview.load_html(html, self.path.as_uri())
        return False

    def on_open(self, _menu_item: Gtk.MenuItem) -> None:
        """Prompt for a Markdown document to open."""
        dialog = Gtk.FileChooserDialog(
            title="Open Markdown",
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OPEN,
            Gtk.ResponseType.ACCEPT,
        )
        markdown_filter = Gtk.FileFilter()
        markdown_filter.set_name("Markdown files")
        for pattern in ("*.md", "*.markdown", "*.MD", "*.MARKDOWN"):
            markdown_filter.add_pattern(pattern)
        dialog.add_filter(markdown_filter)
        all_filter = Gtk.FileFilter()
        all_filter.set_name("All files")
        all_filter.add_pattern("*")
        dialog.add_filter(all_filter)
        response = dialog.run()
        filename = (
            dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        )
        dialog.destroy()
        if filename:
            self.open_path(Path(filename))

    def on_quit(self, _menu_item: Gtk.MenuItem) -> None:
        """Close the viewer window."""
        self.close()

    def on_decide_policy(self, _webview, decision, decision_type) -> bool:
        """Keep document fragments in the viewer and open other links externally."""
        if decision_type != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            return False
        action = decision.get_navigation_action()
        if action.get_navigation_type() != WebKit2.NavigationType.LINK_CLICKED:
            return False
        uri = action.get_request().get_uri()
        if self.path and urldefrag(uri)[0] == self.path.as_uri() and urldefrag(uri)[1]:
            return False
        decision.ignore()
        try:
            Gtk.show_uri_on_window(self, uri, Gtk.get_current_event_time())
        except GLib.Error as error:
            LOG.warning("Could not open link %s: %s", uri, error)
            self.show_error("Could not open the link.", str(error))
        return True


def main() -> int:
    """Run the Markdown viewer application."""
    parser = argparse.ArgumentParser(description="View a Markdown document with mark2.")
    parser.add_argument("file", nargs="?", type=Path, help="Markdown file to open")
    args = parser.parse_args()

    app = Gtk.Application(
        application_id="io.github.geckoblu.mark2view",
        flags=Gio.ApplicationFlags.NON_UNIQUE,
    )

    def activate(application: Gtk.Application) -> None:
        window = Viewer(application)
        window.show_all()
        window.restore_view_settings()
        if args.file is not None:
            window.open_path(args.file)

    app.connect("activate", activate)
    return app.run([])
