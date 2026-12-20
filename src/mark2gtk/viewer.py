"""GTK 3 Markdown viewer."""

import argparse
import logging
from pathlib import Path
from urllib.parse import urldefrag

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gio, GLib, Gtk, WebKit2

from mark2gtk.render import render_file

LOG = logging.getLogger(__name__)


class Viewer(Gtk.ApplicationWindow):
    """Display Markdown documents rendered by mark2."""

    def __init__(self, application: Gtk.Application):
        super().__init__(application=application, title="mark2view")
        self.set_default_size(900, 700)
        self.path = None

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(layout)

        toolbar = Gtk.Toolbar()
        open_button = Gtk.ToolButton.new_from_stock(Gtk.STOCK_OPEN)
        open_button.connect("clicked", self.on_open)
        toolbar.insert(open_button, -1)
        self.reload_button = Gtk.ToolButton.new_from_stock(Gtk.STOCK_REFRESH)
        self.reload_button.set_sensitive(False)
        self.reload_button.connect("clicked", self.on_reload)
        toolbar.insert(self.reload_button, -1)
        layout.pack_start(toolbar, False, False, 0)

        self.webview = WebKit2.WebView()
        self.webview.get_settings().set_enable_javascript(False)
        self.webview.connect("decide-policy", self.on_decide_policy)
        layout.pack_start(self.webview, True, True, 0)

    def show_error(self, message: str, detail: str) -> None:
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
        try:
            path = path.expanduser().resolve()
            html = render_file(path)
        except Exception as error:
            LOG.exception("Could not open %s", path)
            self.show_error("Could not open the Markdown document.", str(error))
            return

        self.path = path
        self.set_title(f"{path.name} - mark2view")
        self.reload_button.set_sensitive(True)
        self.webview.load_html(html, path.as_uri())

    def on_open(self, _button: Gtk.ToolButton) -> None:
        dialog = Gtk.FileChooserDialog(
            title="Open Markdown",
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OPEN, Gtk.ResponseType.ACCEPT,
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
        filename = dialog.get_filename() if response == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        if filename:
            self.open_path(Path(filename))

    def on_reload(self, _button: Gtk.ToolButton) -> None:
        if self.path is not None:
            self.open_path(self.path)

    def on_decide_policy(self, _webview, decision, decision_type) -> bool:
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
