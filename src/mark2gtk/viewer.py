"""GTK 3 Markdown viewer."""

import argparse
import logging
import sys
from pathlib import Path
from urllib.parse import urldefrag

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gio, GLib, Gtk, WebKit2  # pylint: disable=wrong-import-position

from mark2gtk.render import render_file  # pylint: disable=wrong-import-position

LOG = logging.getLogger(__name__)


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


class Viewer(Gtk.ApplicationWindow):
    """Display Markdown documents rendered by mark2."""

    def __init__(self, application: Gtk.Application):
        super().__init__(application=application, title="mark2view")
        application_icon(self)
        self.set_default_size(900, 700)
        self.path = None
        self.file_monitor = None
        self.reload_source_id = 0

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(layout)

        menu_bar = Gtk.MenuBar()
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
        menu_bar.append(file_item)
        layout.pack_start(menu_bar, False, False, 0)

        self.webview = WebKit2.WebView()
        self.webview.get_settings().set_enable_javascript(False)
        self.webview.connect("decide-policy", self.on_decide_policy)
        layout.pack_start(self.webview, True, True, 0)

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
        if args.file is not None:
            window.open_path(args.file)

    app.connect("activate", activate)
    return app.run([])
