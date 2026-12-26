"""GTK 3 Markdown viewer."""

# pylint: disable=too-many-lines

import argparse
import json
import logging
import re
import sys
from pathlib import Path
from urllib.parse import urldefrag
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import (
    Gdk,
    Gio,
    GLib,
    Gtk,
    WebKit2,
)  # pylint: disable=wrong-import-position

from mark2.api import HTMLDocument  # pylint: disable=wrong-import-position
from mark2gtk.render import RenderWorker  # pylint: disable=wrong-import-position
from mark2gtk.settings import (
    Settings,
    ViewSetting,
    settings_path,
)  # pylint: disable=wrong-import-position
from mark2gtk.view_state import (  # pylint: disable=wrong-import-position
    DocumentViewState,
    ViewStateCache,
    bounded_number,
    cache_path,
)

LOG = logging.getLogger(__name__)

ZOOM_IN_ICONS = ("xsi-zoom-in-symbolic", "zoom-in-symbolic", "zoom-in")
ZOOM_OUT_ICONS = ("xsi-zoom-out-symbolic", "zoom-out-symbolic", "zoom-out")
ZOOM_ORIGINAL_ICONS = (
    "xsi-zoom-original-symbolic",
    "zoom-original-symbolic",
    "zoom-original",
)
SEARCH_MAX_MATCH_COUNT = 1000
FIND_REGEX_ICONS = (
    "xsi-use-regex-symbolic",
    "edit-find-symbolic",
    "edit-find",
)
FIND_CASE_ICONS = (
    "xsi-text-case-symbolic",
    "format-text-bold-symbolic",
    "format-text-bold",
)
FIND_WHOLE_WORD_ICONS = (
    "xsi-search-entire-word-symbolic",
    "edit-find-symbolic",
    "edit-find",
)
FIND_WRAP_ICONS = (
    "xsi-search-wrap-symbolic",
    "view-refresh-symbolic",
    "view-refresh",
)

SIDE_PANE_ICONS = (
    "xsi-sidebar-show-symbolic",
    "view-sidebar-symbolic",
    "sidebar-show-symbolic",
    "pane-show-symbolic",
    "view-list-tree-symbolic",
)

READING_POSITION_SCRIPT = """
(() => {
    const generation = GENERATION;
    const maximum = () => Math.max(
        0, document.scrollingElement.scrollHeight - window.innerHeight
    );
    window.mark2viewPosition = () => {
        const extent = maximum();
        return extent ? Math.max(0, Math.min(1, window.scrollY / extent)) : 0;
    };
    const report = () => window.webkit.messageHandlers.readingPosition.postMessage(
        JSON.stringify({generation, position: window.mark2viewPosition()})
    );
    window.scrollTo(0, POSITION * maximum());
    requestAnimationFrame(() => requestAnimationFrame(report));
})();
"""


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


def themed_icon(
    screen, icon_size: Gtk.IconSize, *names: str
) -> Gtk.Image:
    """Create an image using the first available icon name."""
    theme = Gtk.IconTheme.get_for_screen(screen)
    image = Gtk.Image()

    def update_icon(icon_theme: Gtk.IconTheme) -> None:
        for name in names:
            if icon_theme.has_icon(name):
                image.set_from_icon_name(name, icon_size)
                return
        LOG.warning("No icon found for %s", ", ".join(names))
        image.set_from_icon_name(names[-1], icon_size)

    update_icon(theme)
    handler_id = theme.connect("changed", update_icon)
    image.connect("destroy", lambda _image: theme.disconnect(handler_id))
    return image


def menu_icon(screen, *names: str) -> Gtk.Image:
    """Create a menu image using the first available icon name."""
    return themed_icon(screen, Gtk.IconSize.MENU, *names)


def button_icon(screen, *names: str) -> Gtk.Image:
    """Create a button image using the first available icon name."""
    return themed_icon(screen, Gtk.IconSize.BUTTON, *names)


class Viewer(Gtk.ApplicationWindow):  # pylint: disable=too-many-instance-attributes
    """Display Markdown documents rendered by mark2."""

    find_query: str
    find_history: list[str]
    find_current_match: int
    find_match_count: int
    find_search_pending: bool
    find_more_matches: bool
    find_search_source_id: int
    find_controller: WebKit2.FindController
    find_item: Gtk.MenuItem
    find_next_item: Gtk.MenuItem
    find_previous_item: Gtk.MenuItem
    find_bar: Gtk.Box
    find_combo: Gtk.ComboBoxText
    find_entry: Gtk.Entry
    find_status: Gtk.Label
    find_close_button: Gtk.Button
    find_previous_button: Gtk.Button
    find_next_button: Gtk.Button
    find_regex_button: Gtk.ToggleButton
    find_case_button: Gtk.ToggleButton
    find_whole_word_button: Gtk.ToggleButton
    find_wrap_button: Gtk.ToggleButton

    def __init__(self, application: Gtk.Application):
        super().__init__(application=application, title="mark2view")
        application_icon(self)
        self.set_default_size(900, 700)
        self.path = None
        self.file_monitor = self.pending_file_monitor = None
        self.pending_file_changed = False
        self.reload_source_id = 0
        self.state_source_id = 0
        self.position_source_id = 0
        self.document_generation = 0
        self.open_request = self.displayed_request = self.render_request = 0
        self.reload_after_open = self.document_loaded = False
        self.render_worker = RenderWorker()
        self.document_ready = self.destroyed = False
        self.closing = False
        self.close_pending = False
        self.state_error_reported = False
        self.state_cache = ViewStateCache(cache_path())
        self.document_state = DocumentViewState()
        self.outline_restoring = False
        self.outline_scroll_pending = False
        self.window_restore_source_id = 0
        self.window_geometry_source_id = 0
        self.window_restore_phase = None
        self.window_restore_deadline = 0
        self.window_configure_time = 0
        self.presentation_pending = False
        self.presentation_source_id = self.document_presentation_source_id = 0
        self.startup_pending = False
        self.settings = Settings(settings_path())
        self.view_settings = self._load_view_settings()
        self.recent_files, self.recents_error = [], None
        self._load_recent_files()

        self.document_side_pane = True

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(layout)

        self.menu_bar = Gtk.MenuBar()
        self.toolbar = Gtk.Toolbar()
        self.toolbar.set_style(Gtk.ToolbarStyle.ICONS)
        self.toolbar.set_icon_size(Gtk.IconSize.MENU)
        self.add_file_menu()
        self.add_view_menu()
        layout.pack_start(self.menu_bar, False, False, 0)

        self.add_zoom_toolbar()
        layout.pack_start(self.toolbar, False, False, 0)
        self._add_document_view(layout)
        self._update_find_actions()

    def _load_view_settings(self) -> dict[str, bool]:
        """Load visibility preferences or retain the visible defaults."""
        try:
            self.settings_error = None
            return self.settings.load_view()
        except (OSError, ValueError) as error:
            LOG.exception("Could not load view settings")
            self.settings_error = str(error)
            return {"menubar": True, "toolbar": True}

    def _load_recent_files(self) -> None:
        """Load recent paths unless the shared settings file is unreadable."""
        if self.settings_error is not None:
            return
        try:
            self.recent_files = self.settings.load_recent_files()
        except (OSError, ValueError) as error:
            LOG.exception("Could not load recent files")
            self.recents_error = str(error)

    def add_file_menu(self) -> None:
        """Create the file menu with Open and Quit actions."""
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

        self.recents_item = Gtk.MenuItem(label="Recents")
        self.recents_menu = Gtk.Menu()
        self.recents_item.set_submenu(self.recents_menu)
        file_menu.append(self.recents_item)
        self._refresh_recents_menu()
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

    def _add_shortcut(
        self, item: Gtk.MenuItem, shortcut: str, display: bool = True
    ) -> None:
        key, modifiers = Gtk.accelerator_parse(shortcut)

        def activate(_group, _window, _key, _modifiers) -> bool:
            item.activate()
            return True

        self.shortcuts.connect(key, modifiers, Gtk.AccelFlags.VISIBLE, activate)
        if display:
            item.get_child().set_accel(key, modifiers)

    def _add_edit_menu(self) -> None:
        """Create document search actions and their keyboard shortcuts."""
        self.find_query = ""
        self.find_history = []
        self.find_current_match = self.find_match_count = 0
        self.find_search_pending = False
        self.find_more_matches = False
        self.find_search_source_id = 0
        self.find_regex_match_count = None
        edit_item = Gtk.MenuItem(label="Edit")
        edit_menu = Gtk.Menu()
        edit_item.set_submenu(edit_menu)
        self.menu_bar.append(edit_item)

        self.find_item = Gtk.MenuItem(label="Find…")
        self.find_item.connect("activate", self._show_find_bar)
        edit_menu.append(self.find_item)
        self._add_shortcut(self.find_item, "<Primary>f")

        self.find_next_item = Gtk.MenuItem(label="Find Next")
        self.find_next_item.connect("activate", self._find_next)
        edit_menu.append(self.find_next_item)
        self._add_shortcut(self.find_next_item, "<Primary>g")

        self.find_previous_item = Gtk.MenuItem(label="Find Previous")
        self.find_previous_item.connect("activate", self._find_previous)
        edit_menu.append(self.find_previous_item)
        self._add_shortcut(self.find_previous_item, "<Primary><Shift>g")

    def _add_document_view(self, layout: Gtk.Box) -> None:
        """Create the outline, document view, and lifecycle callbacks."""
        manager = WebKit2.UserContentManager()
        manager.connect(
            "script-message-received::readingPosition", self._on_reading_position
        )
        if not manager.register_script_message_handler_in_world(
            "readingPosition", "mark2view"
        ):
            raise RuntimeError("Could not register the reading-position handler")
        self.webview = WebKit2.WebView(user_content_manager=manager)
        self.webview.get_settings().set_enable_javascript(False)
        self.find_controller = self.webview.get_find_controller()
        self.find_controller.connect("found-text", self._on_find_found)
        self.find_controller.connect("failed-to-find-text", self._on_find_failed)
        self.webview.connect("decide-policy", self.on_decide_policy)
        self.webview.connect("load-changed", self._on_load_changed)
        self.webview.connect("notify::zoom-level", self._on_zoom_changed)
        self.document_loading = Gtk.EventBox()
        document_view = self._create_document_container()
        self.connect("delete-event", self._on_delete)
        self.connect("destroy", self._on_destroy)
        self.connect("configure-event", self._on_window_configure)

        self.side_pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        heading_label = Gtk.Label(label="Document Outline")
        heading_label.set_halign(Gtk.Align.START)
        heading_label.set_margin_left(8)
        heading_label.set_margin_right(8)
        heading_label.set_margin_top(6)
        heading_label.set_margin_bottom(6)
        self.side_pane.pack_start(heading_label, False, False, 0)

        self.outline_store = Gtk.TreeStore(str, str, str)
        self.outline_view = Gtk.TreeView(model=self.outline_store)
        self.outline_view.set_headers_visible(False)
        renderer = Gtk.CellRendererText()
        column = Gtk.TreeViewColumn("Heading", renderer, text=0)
        self.outline_view.append_column(column)
        self.outline_view.connect("row-activated", self.on_outline_row_activated)
        self.outline_view.connect("row-expanded", self._on_outline_changed)
        self.outline_view.connect("row-collapsed", self._on_outline_changed)
        self.outline_view.get_selection().connect("changed", self._on_outline_changed)

        self.outline_scroll = Gtk.ScrolledWindow()
        self.outline_scroll.set_policy(
            Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC
        )
        self.outline_scroll.add(self.outline_view)
        adjustment = self.outline_scroll.get_vadjustment()
        adjustment.connect("changed", self._on_outline_scroll_range)
        adjustment.connect("value-changed", self._on_outline_scroll_changed)
        self.side_pane.pack_start(self.outline_scroll, True, True, 0)
        self.side_pane.set_size_request(220, -1)

        self.content = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.content.pack1(self.side_pane, resize=False, shrink=False)
        self.content.pack2(document_view, resize=True, shrink=False)
        self.content.connect("notify::position", self._on_pane_width_changed)
        layout.pack_start(self.content, True, True, 0)

    def _create_document_container(self) -> Gtk.Box:
        """Place the WebView and its bottom search bar in the document pane."""
        container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        document_view = Gtk.Overlay()
        document_view.add(self.webview)
        style = Gtk.CssProvider()
        style.load_from_data(
            b"* { background-color: @theme_bg_color; background-image: none; }"
        )
        self.document_loading.get_style_context().add_provider(
            style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        loading_label = Gtk.Label(label="Loading document...")
        loading_label.show()
        self.document_loading.add(loading_label)
        self.document_loading.set_no_show_all(True)
        document_view.add_overlay(self.document_loading)
        container.pack_start(document_view, True, True, 0)

        self.find_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.find_bar.set_border_width(6)
        self.find_combo = Gtk.ComboBoxText.new_with_entry()
        self.find_combo.set_entry_text_column(0)
        self.find_entry = self.find_combo.get_child()
        self.find_entry.set_placeholder_text("Find in document")
        self.find_entry.connect("changed", self._on_find_changed)
        self.find_entry.connect("activate", self._find_next)
        self.find_entry.connect("key-press-event", self._on_find_key_press)

        find_options = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)

        self.find_regex_button = Gtk.ToggleButton()
        self.find_regex_button.set_image(
            button_icon(self.get_screen(), *FIND_REGEX_ICONS)
        )
        self.find_regex_button.set_tooltip_text("Regular expression")
        self.find_regex_button.connect("toggled", self._on_find_option_changed)
        self.find_regex_button.set_no_show_all(True)
        find_options.pack_start(self.find_regex_button, False, False, 0)

        self.find_case_button = Gtk.ToggleButton()
        self.find_case_button.set_image(
            button_icon(self.get_screen(), *FIND_CASE_ICONS)
        )
        self.find_case_button.set_tooltip_text("Case sensitive")
        self.find_case_button.connect("toggled", self._on_find_option_changed)
        find_options.pack_start(self.find_case_button, False, False, 0)

        self.find_whole_word_button = Gtk.ToggleButton()
        self.find_whole_word_button.set_image(
            button_icon(self.get_screen(), *FIND_WHOLE_WORD_ICONS)
        )
        self.find_whole_word_button.set_tooltip_text("Whole word")
        self.find_whole_word_button.connect("toggled", self._on_find_option_changed)
        self.find_whole_word_button.set_no_show_all(True)
        find_options.pack_start(self.find_whole_word_button, False, False, 0)

        self.find_wrap_button = Gtk.ToggleButton()
        self.find_wrap_button.set_image(
            button_icon(self.get_screen(), *FIND_WRAP_ICONS)
        )
        self.find_wrap_button.set_tooltip_text("Wrap")
        self.find_wrap_button.set_active(True)
        self.find_wrap_button.connect("toggled", self._on_find_option_changed)
        find_options.pack_start(self.find_wrap_button, False, False, 0)
        self.find_bar.pack_start(find_options, False, False, 0)

        self.find_bar.pack_start(self.find_combo, True, True, 0)

        self.find_status = Gtk.Label()
        self.find_bar.pack_start(self.find_status, False, False, 0)

        self.find_next_button = Gtk.Button(label="Next")
        self.find_next_button.set_size_request(80, -1)
        self.find_next_button.connect("clicked", self._find_next)
        self.find_bar.pack_start(self.find_next_button, False, False, 0)
        self.find_previous_button = Gtk.Button(label="Previous")
        self.find_previous_button.set_size_request(80, -1)
        self.find_previous_button.connect("clicked", self._find_previous)
        self.find_bar.pack_start(self.find_previous_button, False, False, 0)
        self.find_close_button = Gtk.Button.new_from_icon_name(
            "xsi-window-close-symbolic", Gtk.IconSize.BUTTON
        )
        self.find_close_button.set_tooltip_text("Close search")
        self.find_close_button.connect("clicked", self._close_find_bar)
        self.find_bar.pack_start(self.find_close_button, False, False, 0)

        self.find_bar.show_all()
        self.find_bar.hide()
        self.find_bar.set_no_show_all(True)
        container.pack_start(self.find_bar, False, False, 0)
        return container

    def add_view_menu(self) -> None:
        """Create menus and window-wide keyboard shortcuts."""
        self.shortcuts = Gtk.AccelGroup()
        self.add_accel_group(self.shortcuts)
        self._add_edit_menu()

        view_item = Gtk.MenuItem(label="View")
        view_menu = Gtk.Menu()
        view_item.set_submenu(view_menu)
        self.menu_bar.append(view_item)

        menubar_item = Gtk.CheckMenuItem(label="Menubar")
        menubar_item.set_active(self.view_settings["menubar"])
        menubar_item.connect("toggled", self.on_visibility_toggled, "menubar")
        view_menu.append(menubar_item)
        self._add_shortcut(menubar_item, "<Primary><Shift>m")

        toolbar_item = Gtk.CheckMenuItem(label="Toolbar")
        toolbar_item.set_active(self.view_settings["toolbar"])
        toolbar_item.connect("toggled", self.on_visibility_toggled, "toolbar")
        view_menu.append(toolbar_item)
        self._add_shortcut(toolbar_item, "<Primary><Shift>t")

        self.side_pane_item = Gtk.CheckMenuItem(label="Side Pane")
        self.side_pane_item.set_active(self.document_side_pane)
        self.side_pane_item.connect("toggled", self.on_side_pane_toggled)
        view_menu.append(self.side_pane_item)
        self._add_shortcut(self.side_pane_item, "F9")

        view_menu.append(Gtk.SeparatorMenuItem())
        self.fullscreen_item = Gtk.CheckMenuItem(label="Fullscreen")
        self.fullscreen_handler_id = self.fullscreen_item.connect(
            "toggled", self.on_fullscreen_toggled
        )
        self.connect("window-state-event", self.on_window_state)
        view_menu.append(self.fullscreen_item)
        self._add_shortcut(self.fullscreen_item, "F11")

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
            self._add_shortcut(item, shortcut)
            if factor > 1:
                self._add_shortcut(item, "<Primary>equal", display=False)

        original_size = Gtk.ImageMenuItem(label="Original size")
        original_size.set_image(menu_icon(self.get_screen(), *ZOOM_ORIGINAL_ICONS))
        original_size.set_always_show_image(True)
        original_size.connect("activate", self.on_original_size)
        view_menu.append(original_size)
        self._add_shortcut(original_size, "<Primary>0")

    def _update_find_actions(self) -> None:
        available = self.document_loaded and not self.destroyed
        has_results = (
            available and not self.find_search_pending and self.find_match_count > 0
        )
        self.find_item.set_sensitive(available)
        self.find_next_item.set_sensitive(has_results)
        self.find_previous_item.set_sensitive(has_results)
        self.find_next_button.set_sensitive(has_results)
        self.find_previous_button.set_sensitive(has_results)

    def _show_find_bar(self, _item=None) -> None:
        if not self.document_loaded or self.destroyed:
            return
        self.find_bar.show()
        self.find_entry.grab_focus()
        self.find_entry.select_region(0, -1)

    def _close_find_bar(self, _widget=None) -> None:
        self._remember_find_query()
        if self.find_search_source_id:
            GLib.source_remove(self.find_search_source_id)
            self.find_search_source_id = 0
        self.find_controller.search_finish()
        self.find_query = ""
        self.find_current_match = self.find_match_count = 0
        self.find_search_pending = False
        self.find_more_matches = False
        self.find_entry.set_text("")
        self.find_status.set_text("")
        self.find_bar.hide()
        self._update_find_actions()
        self.webview.grab_focus()

    def _on_find_key_press(self, _entry, event) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self._close_find_bar()
            return True
        return False

    def _on_find_changed(self, entry: Gtk.Entry) -> None:
        self.find_query = entry.get_text()
        self.find_current_match = self.find_match_count = 0
        self.find_regex_match_count = None
        self.find_search_pending = bool(self.find_query and self.document_loaded)
        self.find_more_matches = False
        if self.find_search_source_id:
            GLib.source_remove(self.find_search_source_id)
            self.find_search_source_id = 0
        if not self.find_query or not self.document_loaded:
            self.find_controller.search_finish()
            self.find_search_pending = False
            self.find_status.set_text("")
        else:
            self.find_search_source_id = GLib.timeout_add(150, self._run_find_search)
        self._update_find_actions()

    def _on_find_option_changed(self, _button: Gtk.ToggleButton) -> None:
        if self.find_query:
            self.find_current_match = self.find_match_count = 0
            self.find_regex_match_count = None
            if self.find_search_source_id:
                GLib.source_remove(self.find_search_source_id)
                self.find_search_source_id = 0
            self.find_search_pending = True
            self.find_search_source_id = GLib.timeout_add(150, self._run_find_search)
            self._update_find_actions()

    def _get_find_options(self) -> WebKit2.FindOptions:
        options = WebKit2.FindOptions.NONE
        if not self.find_case_button.get_active():
            options |= WebKit2.FindOptions.CASE_INSENSITIVE
        if self.find_whole_word_button.get_active():
            options |= WebKit2.FindOptions.AT_WORD_STARTS
        if self.find_wrap_button.get_active():
            options |= WebKit2.FindOptions.WRAP_AROUND
        return options

    def _run_find_search(self) -> bool:
        self.find_search_source_id = 0
        self._search_document()
        return False

    def _search_document(self) -> None:
        if not self.find_query or not self.document_loaded:
            return
        if self.find_search_source_id:
            GLib.source_remove(self.find_search_source_id)
            self.find_search_source_id = 0
        self.find_search_pending = True
        options = self._get_find_options()

        search_text = self.find_query
        if self.find_regex_button.get_active():
            flags = 0 if self.find_case_button.get_active() else re.IGNORECASE
            pattern_text = (
                rf"\b(?:{self.find_query})\b"
                if self.find_whole_word_button.get_active()
                else self.find_query
            )
            try:
                pattern = re.compile(pattern_text, flags)
            except re.error as error:
                self.find_search_pending = False
                self.find_status.set_text("Invalid regular expression")
                self.find_controller.search_finish()
                self._update_find_actions()
                return

            if self.path is not None:
                try:
                    text = self.path.read_text(encoding="utf-8")
                    matches = list(pattern.finditer(text))
                    if matches:
                        search_text = matches[0].group(0)
                        self.find_regex_match_count = len(matches)
                    else:
                        self.find_regex_match_count = 0
                        self.find_search_pending = False
                        self.find_current_match = self.find_match_count = 0
                        self.find_status.set_text("0 of 0")
                        self.find_controller.search_finish()
                        self._update_find_actions()
                        return
                except (OSError, UnicodeDecodeError):
                    self.find_regex_match_count = None

        self.find_controller.search(search_text, options, SEARCH_MAX_MATCH_COUNT)

    def _on_find_found(self, _controller, match_count: int) -> None:
        if not self.find_query:
            return
        if self.find_search_pending:
            self.find_search_pending = False
            if not self.find_match_count:
                self.find_more_matches = match_count > SEARCH_MAX_MATCH_COUNT
                if self.find_regex_match_count is not None:
                    self.find_match_count = min(
                        self.find_regex_match_count, SEARCH_MAX_MATCH_COUNT
                    )
                    self.find_more_matches = (
                        self.find_regex_match_count > SEARCH_MAX_MATCH_COUNT
                    )
                else:
                    self.find_match_count = min(match_count, SEARCH_MAX_MATCH_COUNT)
        if not self.find_current_match:
            self.find_current_match = 1
        self._show_find_position()
        self._update_find_actions()

    def _on_find_failed(self, _controller) -> None:
        if self.find_query:
            self.find_current_match = self.find_match_count = 0
            self.find_search_pending = False
            self.find_more_matches = False
            self._show_find_position()
            self._update_find_actions()

    def _show_find_position(self) -> None:
        if not self.find_search_pending:
            total = (
                f"{self.find_match_count}+"
                if self.find_more_matches
                else str(self.find_match_count)
            )
            self.find_status.set_text(f"{self.find_current_match} of {total}")

    def _remember_find_query(self) -> None:
        query = self.find_entry.get_text().strip()
        if query and query not in self.find_history:
            self.find_history.append(query)
            self.find_combo.append_text(query)

    def _find_next(self, _widget=None) -> None:
        if self.find_entry.get_text() != self.find_query:
            self._on_find_changed(self.find_entry)
            self._search_document()
            return
        if self.find_search_source_id:
            self._search_document()
            return
        if self.find_query and self.find_match_count and not self.find_search_pending:
            self._remember_find_query()
            self.find_current_match = (
                self.find_current_match % self.find_match_count + 1
            )
            self.find_search_pending = True
            self._show_find_position()
            self._update_find_actions()
            self.find_controller.search_next()

    def _find_previous(self, _widget=None) -> None:
        if self.find_entry.get_text() != self.find_query:
            self._on_find_changed(self.find_entry)
            self._search_document()
            return
        if self.find_search_source_id:
            self._search_document()
            return
        if self.find_query and self.find_match_count and not self.find_search_pending:
            self._remember_find_query()
            self.find_current_match = (
                self.find_current_match - 2
            ) % self.find_match_count + 1
            self.find_search_pending = True
            self._show_find_position()
            self._update_find_actions()
            self.find_controller.search_previous()

    def add_zoom_toolbar(self) -> None:
        """Add right-aligned zoom controls to the toolbar."""
        self.side_pane_button = Gtk.ToggleToolButton()
        self.side_pane_button.set_icon_widget(
            menu_icon(self.get_screen(), *SIDE_PANE_ICONS)
        )
        self.side_pane_button.set_label("Side Pane")
        self.side_pane_button.set_tooltip_text("Side Pane")
        self.side_pane_button.set_active(self.document_side_pane)
        self.side_pane_button.connect("toggled", self.on_side_pane_toolbar_toggled)
        self.toolbar.insert(self.side_pane_button, 0)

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
        self._set_side_pane_visible(self.document_side_pane)
        if self.settings_error is not None:
            self.show_error("Could not load view settings.", self.settings_error)
        if self.recents_error is not None:
            self.show_error("Could not load recent files.", self.recents_error)

    def _refresh_recents_menu(self) -> None:
        """Rebuild the File > Recents submenu from the most recent paths."""
        for item in self.recents_menu.get_children():
            self.recents_menu.remove(item)
        if not self.recent_files:
            empty_item = Gtk.MenuItem(label="No recent files")
            empty_item.set_sensitive(False)
            self.recents_menu.append(empty_item)
        else:
            for path in self.recent_files:
                item = Gtk.MenuItem(label=path.name)
                item.set_tooltip_text(str(path))
                item.connect("activate", self._on_recent_file, path)
                self.recents_menu.append(item)
        self.recents_menu.show_all()

    def _on_recent_file(self, _menu_item: Gtk.MenuItem, path: Path) -> None:
        """Open the selected recent document."""
        self.open_path(path)

    def _record_recent_file(self, path: Path) -> None:
        """Persist a successfully opened document and update its submenu."""
        self.recent_files = [path] + [
            recent_path for recent_path in self.recent_files if recent_path != path
        ]
        self.recent_files = self.recent_files[:10]
        self._refresh_recents_menu()
        try:
            self.settings.save_recent_file(path)
        except (OSError, ValueError) as error:
            LOG.exception("Could not save recent files")
            self.show_error("Could not save recent files.", str(error))

    def _present_initial_window(self) -> None:
        """Show a file-launch window after restoring its saved geometry."""
        if not self.startup_pending:
            return
        self.startup_pending = False
        self.show_all()
        self.restore_view_settings()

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

    def on_side_pane_toggled(self, item: Gtk.CheckMenuItem) -> None:
        """Apply and cache the document's menu toggle."""
        self._set_side_pane_visible(item.get_active())
        self._schedule_state_save()

    def on_side_pane_toolbar_toggled(self, item: Gtk.ToggleToolButton) -> None:
        """Synchronize the toolbar toggle with the menu and pane."""
        self._set_side_pane_visible(item.get_active())
        self._schedule_state_save()

    def _set_side_pane_visible(self, visible: bool) -> None:
        """Apply side-pane visibility to the pane and both controls."""
        self.document_side_pane = visible
        self.document_state.side_pane = visible
        self.side_pane.set_visible(visible)
        self.side_pane_item.handler_block_by_func(self.on_side_pane_toggled)
        self.side_pane_item.set_active(visible)
        self.side_pane_item.handler_unblock_by_func(self.on_side_pane_toggled)
        self.side_pane_button.handler_block_by_func(self.on_side_pane_toolbar_toggled)
        self.side_pane_button.set_active(visible)
        self.side_pane_button.handler_unblock_by_func(self.on_side_pane_toolbar_toggled)

    def on_fullscreen_toggled(self, item: Gtk.CheckMenuItem) -> None:
        """Enter or leave fullscreen."""
        if item.get_active():
            self.fullscreen()
        else:
            self.unfullscreen()

    def maximize(self) -> None:  # pylint: disable=arguments-differ
        """Snapshot normal geometry before requesting maximization."""
        self._capture_window_state()
        super().maximize()

    def fullscreen(self) -> None:  # pylint: disable=arguments-differ
        """Snapshot normal geometry before requesting fullscreen."""
        self._capture_window_state()
        super().fullscreen()

    def on_window_state(self, _window, event) -> bool:
        """Reflect window-manager fullscreen changes in the menu."""
        if event.changed_mask & Gdk.WindowState.FULLSCREEN:
            active = bool(event.new_window_state & Gdk.WindowState.FULLSCREEN)
            self.fullscreen_item.handler_block(self.fullscreen_handler_id)
            self.fullscreen_item.set_active(active)
            self.fullscreen_item.handler_unblock(self.fullscreen_handler_id)
        if self.path is not None and self.window_restore_phase is None:
            self.document_state.window.maximized = bool(
                event.new_window_state & Gdk.WindowState.MAXIMIZED
            )
            self.document_state.window.fullscreen = bool(
                event.new_window_state & Gdk.WindowState.FULLSCREEN
            )
            self._schedule_state_save()
        return False

    def _on_window_configure(self, _window, _event) -> bool:
        self.window_configure_time = GLib.get_monotonic_time()
        if self.window_restore_phase is None and not self.close_pending:
            if self.window_geometry_source_id:
                GLib.source_remove(self.window_geometry_source_id)
            self.window_geometry_source_id = GLib.timeout_add(
                150, self._finish_window_configure
            )
            self._schedule_state_save()
        return False

    def _finish_window_configure(self) -> bool:
        self.window_geometry_source_id = 0
        self._capture_window_state()
        return False

    def _capture_window_state(self) -> None:
        if self.path is None or self.window_restore_phase is not None or self.destroyed:
            return
        window = self.get_window()
        if window is None:
            return
        flags = window.get_state()
        state = self.document_state.window
        state.maximized = bool(flags & Gdk.WindowState.MAXIMIZED)
        state.fullscreen = bool(flags & Gdk.WindowState.FULLSCREEN)
        if not (state.maximized or state.fullscreen):
            state.width, state.height = self.get_size()
            state.x, state.y = self.get_position()

    def _restore_window_state(self) -> None:
        """Restore normal geometry before requesting maximized/fullscreen modes."""
        if self.window_restore_source_id:
            GLib.source_remove(self.window_restore_source_id)
        self.window_restore_phase = "normal"
        self.window_restore_deadline = GLib.get_monotonic_time() + 5_000_000
        if not self.get_mapped():
            self._prepare_initial_presentation()
            self.realize()
            self._apply_normal_geometry()
            self.content.set_position(self.document_state.pane_width)
            self.window_configure_time = GLib.get_monotonic_time()
            self.window_restore_phase = "mode"
            if self.document_state.window.maximized:
                self.maximize()
            if self.document_state.window.fullscreen:
                self.fullscreen()
        else:
            self.unfullscreen()
            self.unmaximize()
        self.window_restore_source_id = GLib.timeout_add(50, self._restore_window_step)

    def _prepare_initial_presentation(self) -> None:
        """Allow mapped layout without displaying intermediate startup frames."""
        if self.presentation_pending or not self.get_screen().is_composited():
            return
        self.presentation_pending = True
        Gtk.Widget.set_opacity(self, 0.0)

        def timeout() -> bool:
            LOG.warning("Showing the window before document startup finished")
            return self._reveal_initial_presentation()

        self.presentation_source_id = GLib.timeout_add_seconds(5, timeout)

    def _reveal_initial_presentation(self) -> bool:
        if self.presentation_source_id:
            GLib.source_remove(self.presentation_source_id)
            self.presentation_source_id = 0
        if self.presentation_pending and not self.destroyed:
            self.presentation_pending = False
            Gtk.Widget.set_opacity(self, 1.0)
        return False

    def _prepare_document_presentation(self) -> None:
        if self.document_presentation_source_id:
            GLib.source_remove(self.document_presentation_source_id)
        self.document_loading.show()

        def timeout() -> bool:
            LOG.warning("Showing the document before its position was restored")
            return self._reveal_document_presentation()

        self.document_presentation_source_id = GLib.timeout_add_seconds(5, timeout)

    def _reveal_document_presentation(self) -> bool:
        if self.document_presentation_source_id:
            GLib.source_remove(self.document_presentation_source_id)
            self.document_presentation_source_id = 0
        self.document_loading.hide()
        return False

    def _restore_window_step(self) -> bool:
        state = self.document_state.window
        now = GLib.get_monotonic_time()
        window = self.get_window()
        if self.destroyed or window is None:
            self.window_restore_source_id = 0
            self.window_restore_phase = None
            return False
        flags = window.get_state()
        modes = Gdk.WindowState.FULLSCREEN | Gdk.WindowState.MAXIMIZED
        if self.window_restore_phase == "normal" and not flags & modes:
            self._apply_normal_geometry()
            self.window_configure_time = now
            self.window_restore_phase = "geometry"
        elif now - self.window_configure_time >= 150_000:
            if self.window_restore_phase == "geometry":
                self.content.set_position(
                    min(
                        self.document_state.pane_width,
                        self.content.get_property("max-position"),
                    )
                )
                if state.maximized:
                    self.maximize()
                if state.fullscreen:
                    self.fullscreen()
                self.window_configure_time = now
                self.window_restore_phase = "mode"
            elif bool(flags & Gdk.WindowState.FULLSCREEN) == state.fullscreen and (
                state.fullscreen
                or bool(flags & Gdk.WindowState.MAXIMIZED) == state.maximized
            ):
                self._finish_window_restore()
                return False
        if now >= self.window_restore_deadline:
            LOG.warning("The window manager did not finish restoring document geometry")
            self._finish_window_restore()
            return False
        return True

    def _apply_normal_geometry(self) -> None:
        state = self.document_state.window
        display = self.get_display()
        monitor = (
            display.get_monitor_at_point(state.x, state.y)
            if state.x is not None
            else display.get_monitor_at_window(self.get_window())
        )
        if monitor is None:
            LOG.warning("No monitor available to constrain saved window geometry")
            self.resize(state.width, state.height)
            if state.x is not None:
                self.move(state.x, state.y)
            return
        area = monitor.get_workarea()
        width, height = min(state.width, area.width), min(state.height, area.height)
        self.resize(width, height)
        if state.x is not None:
            self.move(
                max(area.x, min(state.x, area.x + area.width - width)),
                max(area.y, min(state.y, area.y + area.height - height)),
            )

    def _finish_window_restore(self) -> None:
        self.window_restore_source_id = 0
        self.window_restore_phase = None
        self._capture_window_state()
        self._restore_outline_scroll()
        if self.document_loaded:
            self._restore_reading_position(self._search_document)

    def on_zoom(self, _item: Gtk.Widget, factor: float) -> None:
        """Adjust the document zoom within usable bounds."""
        zoom = self.webview.get_zoom_level() * factor
        self.webview.set_zoom_level(max(0.25, min(5.0, zoom)))

    def on_original_size(self, _item: Gtk.Widget) -> None:
        """Restore the document's default zoom."""
        self.webview.set_zoom_level(1.0)

    def _on_zoom_changed(self, _webview, _property) -> None:
        """Cache zoom changes from any of the viewer controls."""
        self.document_state.zoom = self.webview.get_zoom_level()
        self._schedule_state_save()

    def _schedule_state_save(self) -> None:
        if self.path is None or not self.document_ready or self.destroyed:
            return
        if self.state_source_id:
            GLib.source_remove(self.state_source_id)
        self.state_source_id = GLib.timeout_add(500, self._save_current_state)

    def _state_error(self, message: str, error: Exception) -> None:
        LOG.error("%s: %s", message, error, exc_info=True)
        self._reveal_document_presentation()
        self._reveal_initial_presentation()
        self._present_initial_window()
        if not self.state_error_reported and not self.destroyed:
            self.state_error_reported = True
            self.show_error(message, str(error))

    def _save_current_state(self) -> bool:
        if self.state_source_id:
            GLib.source_remove(self.state_source_id)
            self.state_source_id = 0
        if self.path is not None:
            if not self.destroyed:
                self._capture_outline_state()
                self._capture_window_state()
            try:
                self.state_cache.save(self.path, self.document_state)
                self.state_error_reported = False
            except (OSError, ValueError) as error:
                self._state_error("Could not save document view state.", error)
        return False

    def _on_reading_position(self, _manager, result) -> None:
        """Accept scroll reports only from the currently rendered document."""
        if self.destroyed or self.path is None:
            return
        try:
            data = json.loads(result.get_js_value().to_string())
            if not isinstance(data, dict) or not bounded_number(
                data.get("position"), 0.0, 1.0
            ):
                raise ValueError("Invalid reading-position report")
            if data.get("generation") != self.document_generation:
                return
        except (ValueError, GLib.Error) as error:
            self._state_error("Could not read document position.", error)
            return
        self.document_state.reading_position = data["position"]
        self.document_ready = True
        self._restore_outline_scroll()
        self.outline_scroll_pending = False
        self._reveal_document_presentation()
        self._reveal_initial_presentation()
        if not self.position_source_id:
            self.position_source_id = GLib.timeout_add(250, self._poll_position)
        self._schedule_state_save()

    def _on_load_changed(self, _webview, event) -> None:
        """Restore scrolling after the document and its resources load."""
        if event != WebKit2.LoadEvent.FINISHED or self.path is None or self.destroyed:
            return
        self.document_loaded = True
        self._update_find_actions()
        if self.window_restore_phase is None:
            self._restore_reading_position(self._search_document)

    def _restore_reading_position(
        self, completed: Callable[[], None] | None = None
    ) -> None:
        script = READING_POSITION_SCRIPT.replace(
            "GENERATION", str(self.document_generation)
        ).replace("POSITION", json.dumps(self.document_state.reading_position))
        self._evaluate_script(script, completed)

    def _evaluate_script(
        self, script: str, completed: Callable[[], None] | None = None
    ) -> None:
        generation = self.document_generation

        def finished(webview, result, _data) -> None:
            if self.destroyed or generation != self.document_generation:
                return
            try:
                webview.evaluate_javascript_finish(result)
            except GLib.Error as error:
                self._state_error("Could not access document position.", error)
            if completed is not None:
                completed()

        self.webview.evaluate_javascript(
            script, -1, "mark2view", None, None, finished, None
        )

    def _poll_position(self) -> bool:
        # WebKit disables scroll event handlers along with document JavaScript.
        if self.document_ready and not self.close_pending:
            self._capture_position()
        return True

    def _capture_position(self, completed: Callable[[], None] | None = None) -> None:
        """Sample scrolling, optionally flushing before replacing the view."""
        if not self.document_ready or self.path is None:
            if completed is not None:
                self._save_current_state()
                completed()
            return
        generation = self.document_generation

        def finished(webview, result, _data) -> None:
            if self.destroyed or generation != self.document_generation:
                return
            try:
                value = webview.evaluate_javascript_finish(result).to_double()
                if not bounded_number(value, 0.0, 1.0):
                    raise ValueError("Invalid document reading position")
                if self.document_state.reading_position != value:
                    self.document_state.reading_position = value
                    self._schedule_state_save()
            except (GLib.Error, ValueError) as error:
                self._state_error("Could not read document position.", error)
            if completed is not None:
                self._save_current_state()
                completed()

        self.webview.evaluate_javascript(
            "window.mark2viewPosition()", -1, "mark2view", None, None, finished, None
        )

    def _on_delete(self, _window, _event) -> bool:
        """Wait for the final snapshot when closing through Quit or the WM."""
        if self.closing or self.path is None:
            return False
        if not self.close_pending:
            self.close_pending = True

            def close() -> None:
                self.closing = True
                self.close()

            self._capture_position(close)
        return True

    def _on_destroy(self, _window) -> None:
        """Flush known state and stop document-specific timers and monitors."""
        self.destroyed = True
        self.render_worker.close()
        self._stop_pending_monitor()
        if self.find_search_source_id:
            GLib.source_remove(self.find_search_source_id)
            self.find_search_source_id = 0
        if self.document_presentation_source_id:
            GLib.source_remove(self.document_presentation_source_id)
            self.document_presentation_source_id = 0
        if self.presentation_source_id:
            GLib.source_remove(self.presentation_source_id)
            self.presentation_source_id = 0
        if self.window_geometry_source_id:
            GLib.source_remove(self.window_geometry_source_id)
            self.window_geometry_source_id = 0
        if self.window_restore_source_id:
            GLib.source_remove(self.window_restore_source_id)
            self.window_restore_source_id = 0
        if self.position_source_id:
            GLib.source_remove(self.position_source_id)
            self.position_source_id = 0
        self._save_current_state()
        self._stop_watching()

    def _populate_outline(self, headings: list[tuple[int, str, str]]) -> None:
        """Replace the outline tree with the document headings."""
        self.outline_restoring = True
        self.outline_scroll_pending = True
        self.outline_store.clear()
        parents = {}
        counts = {}
        for level, title, fragment in headings:
            parent = None
            lineage = []
            for candidate_level in range(level - 1, 0, -1):
                if candidate_level in parents:
                    parent, lineage = parents[candidate_level]
                    break
            sibling = (json.dumps(lineage), title)
            counts[sibling] = counts.get(sibling, 0) + 1
            lineage = lineage + [(title, counts[sibling])]
            key = json.dumps(lineage)
            iter_heading = self.outline_store.append(parent, (title, fragment, key))
            parents[level] = (iter_heading, lineage)
            for stale_level in list(parents):
                if stale_level > level:
                    del parents[stale_level]
        self._restore_outline_state()
        self.outline_restoring = False

    def _capture_outline_state(self) -> None:
        if self.outline_restoring or self.path is None:
            return
        expanded = []

        def collect(model, path, tree_iter, _data):
            if self.outline_view.row_expanded(path):
                expanded.append(model.get_value(tree_iter, 2))
            return False

        self.outline_store.foreach(collect, None)
        state = self.document_state.outline
        state.expanded = expanded
        model, tree_iter = self.outline_view.get_selection().get_selected()
        state.selected = (
            model.get_value(tree_iter, 2) if tree_iter is not None else None
        )
        if not self.outline_scroll_pending:
            adjustment = self.outline_scroll.get_vadjustment()
            extent = adjustment.get_upper() - adjustment.get_page_size()
            state.scroll = (
                max(0.0, min(1.0, adjustment.get_value() / extent))
                if extent > 0
                else 0.0
            )

    def _restore_outline_state(self) -> None:
        paths = {}

        def collect(model, path, tree_iter, _data):
            paths[model.get_value(tree_iter, 2)] = path.copy()
            return False

        self.outline_store.foreach(collect, None)
        state = self.document_state.outline
        for path in sorted(
            (paths[key] for key in state.expanded if key in paths),
            key=lambda path: path.get_depth(),
        ):
            self.outline_view.expand_row(path, False)
        if state.selected in paths:
            self.outline_view.get_selection().select_path(paths[state.selected])

    def _on_outline_changed(self, *_args) -> None:
        if not self.outline_restoring:
            self._capture_outline_state()
            self._schedule_state_save()

    def _restore_outline_scroll(self) -> None:
        adjustment = self.outline_scroll.get_vadjustment()
        extent = max(0.0, adjustment.get_upper() - adjustment.get_page_size())
        adjustment.set_value(self.document_state.outline.scroll * extent)

    def _on_outline_scroll_range(self, _adjustment) -> None:
        if self.outline_scroll_pending:
            self._restore_outline_scroll()

    def _on_outline_scroll_changed(self, _adjustment) -> None:
        if not self.outline_restoring and not self.outline_scroll_pending:
            self._capture_outline_state()
            self._schedule_state_save()

    def _on_pane_width_changed(self, _paned, _property) -> None:
        if self.window_restore_phase is None and not self.outline_restoring:
            self.document_state.pane_width = max(1, self.content.get_position())
            self._schedule_state_save()

    def on_outline_row_activated(self, _view: Gtk.TreeView, tree_path, _column) -> None:
        """Navigate the WebView to the activated heading."""
        tree_iter = self.outline_store.get_iter(tree_path)
        fragment = self.outline_store.get_value(tree_iter, 1)
        self._navigate_to_heading(fragment)

    def _navigate_to_heading(self, fragment: str) -> None:
        if self.path is not None:
            self._evaluate_script(
                f"document.getElementById({json.dumps(fragment)})?.scrollIntoView()"
            )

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
        if self.destroyed or self.close_pending:
            return
        if self.path is None and not self.get_mapped():
            self._prepare_initial_presentation()
            self._prepare_document_presentation()
        self.open_request += 1
        self._stop_pending_monitor()
        try:
            path = path.expanduser().resolve()
        except (OSError, RuntimeError) as error:
            self.render_request += 1
            self._render_finished(
                path, None, error, (self.render_request, self.open_request, True)
            )
            return
        self._monitor_pending_file(path)
        self._request_render(path, opening=True)

    def _monitor_pending_file(self, path: Path) -> None:
        self.pending_file_changed = False

        def changed(monitor, file, other_file, event_type) -> None:
            if monitor is self.file_monitor:
                self.on_file_changed(monitor, file, other_file, event_type)
            elif monitor is self.pending_file_monitor:
                paths = {file.get_path()}
                if other_file is not None:
                    paths.add(other_file.get_path())
                if str(path) in paths:
                    self.pending_file_changed = True

        try:
            directory = Gio.File.new_for_path(str(path.parent))
            self.pending_file_monitor = directory.monitor_directory(
                Gio.FileMonitorFlags.WATCH_MOVES, None
            )
            self.pending_file_monitor.connect("changed", changed)
        except GLib.Error as error:
            LOG.warning("Could not monitor pending document %s: %s", path, error)

    def _stop_pending_monitor(self) -> None:
        if self.pending_file_monitor is not None:
            self.pending_file_monitor.cancel()
            self.pending_file_monitor = None
        self.pending_file_changed = False

    def _request_render(self, path: Path, *, opening: bool) -> None:
        self.render_request += 1
        request = (self.render_request, self.open_request, opening)

        def finished(
            resolved: Path, document: HTMLDocument | None, error: Exception | None
        ) -> None:
            GLib.idle_add(
                self._render_finished,
                resolved,
                document,
                error,
                request,
            )

        self.render_worker.submit(path, finished)

    def _render_finished(
        self,
        path: Path,
        document: HTMLDocument | None,
        error: Exception | None,
        request: tuple[int, int, bool],
    ) -> bool:
        render_request, open_request, opening = request
        if (
            self.destroyed
            or self.close_pending
            or render_request != self.render_request
            or open_request != self.open_request
        ):
            return False
        if error is not None:
            action = "open" if opening else "reload"
            LOG.error(
                "Could not %s %s",
                action,
                path,
                exc_info=(type(error), error, error.__traceback__),
            )
            if opening:
                self._stop_pending_monitor()
                self.displayed_request = self.open_request
                if self.path is None:
                    self._reveal_document_presentation()
                    self._reveal_initial_presentation()
                    self._present_initial_window()
                if self.reload_after_open:
                    self.reload_after_open = False
                    self._schedule_reload()
            self.show_error(f"Could not {action} the Markdown document.", str(error))
            return False
        if document is None:
            raise RuntimeError("Render worker returned no document or error")

        def display() -> None:
            if (
                self.destroyed
                or self.close_pending
                or render_request != self.render_request
                or open_request != self.open_request
            ):
                return
            if opening:
                self._display_document(path, document)
            elif self.path == path:
                self.document_ready = False
                self.document_loaded = False
                self.find_controller.search_finish()
                self.find_current_match = self.find_match_count = 0
                self.find_search_pending = False
                self.find_more_matches = False
                self.find_status.set_text("")
                self._update_find_actions()
                self.document_generation += 1
                self._prepare_document_presentation()
                self.webview.load_html(document.html, path.as_uri())
                self._populate_outline(document.headings)

        self._capture_position(display)
        return False

    def _display_document(self, path: Path, document: HTMLDocument) -> None:
        self._stop_watching()
        self._close_find_bar()
        self.document_ready = False
        self.document_loaded = False
        self._update_find_actions()
        self.document_generation += 1
        self.displayed_request = self.open_request
        self.reload_after_open = False
        self.path = path
        self._record_recent_file(path)
        self._prepare_document_presentation()
        self.set_title(f"{path.name} - mark2view")
        try:
            self.document_state = self.state_cache.load(path)
        except (OSError, ValueError) as error:
            self.document_state = DocumentViewState()
            self._state_error("Could not load document view state.", error)
        self._set_side_pane_visible(self.document_state.side_pane)
        self.webview.set_zoom_level(self.document_state.zoom)
        self._restore_window_state()
        self._present_initial_window()
        changed_while_opening = self.pending_file_changed
        self.file_monitor = self.pending_file_monitor
        self.pending_file_monitor = None
        self.pending_file_changed = False
        if self.file_monitor is None:
            try:
                directory = Gio.File.new_for_path(str(path.parent))
                self.file_monitor = directory.monitor_directory(
                    Gio.FileMonitorFlags.WATCH_MOVES, None
                )
                self.file_monitor.connect("changed", self.on_file_changed)
            except GLib.Error as error:
                LOG.exception("Could not monitor %s", path)
                self.show_error("Could not monitor the Markdown document.", str(error))
        self.webview.load_html(document.html, path.as_uri())
        self._populate_outline(document.headings)
        if changed_while_opening:
            self._schedule_reload()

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
        if self.displayed_request != self.open_request:
            self.reload_after_open = True
            return
        self.render_request += 1
        self._schedule_reload()

    def _schedule_reload(self) -> None:
        if self.reload_source_id:
            GLib.source_remove(self.reload_source_id)
        self.reload_source_id = GLib.timeout_add(150, self._reload_modified_file)

    def _reload_modified_file(self) -> bool:
        self.reload_source_id = 0
        if (
            self.path is None
            or self.displayed_request != self.open_request
            or self.destroyed
            or self.close_pending
        ):
            return False
        self._request_render(self.path, opening=False)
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
        if args.file is not None:
            window.startup_pending = True
            window.open_path(args.file)
        else:
            window.show_all()
            window.restore_view_settings()

    app.connect("activate", activate)
    return app.run([])
