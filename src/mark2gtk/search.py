"""Search controls for a rendered document."""

import re
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2  # pylint: disable=wrong-import-position

SEARCH_MAX_MATCH_COUNT = 1000
FIND_REGEX_ICONS = ("xsi-use-regex-symbolic", "edit-find-symbolic", "edit-find")
FIND_CASE_ICONS = ("xsi-text-case-symbolic", "format-text-bold-symbolic", "format-text-bold")
FIND_WHOLE_WORD_ICONS = (
    "xsi-search-entire-word-symbolic", "edit-find-symbolic", "edit-find"
)
FIND_WRAP_ICONS = ("xsi-search-wrap-symbolic", "view-refresh-symbolic", "view-refresh")


class Search:  # pylint: disable=too-many-instance-attributes
    """Own the search bar, its state, and the WebKit find controller."""

    def __init__(
        self,
        webview: WebKit2.WebView,
        menu_items: tuple[Gtk.MenuItem, Gtk.MenuItem, Gtk.MenuItem],
        context: Callable[[], tuple[Path | None, bool, bool]],
        icon: Callable[..., Gtk.Image],
    ):
        self.webview = webview
        self.find_item, self.find_next_item, self.find_previous_item = menu_items
        self.context = context
        self.find_query = ""
        self.find_history: list[str] = []
        self.find_current_match = self.find_match_count = 0
        self.find_search_pending = False
        self.find_more_matches = False
        self.find_search_source_id = 0
        self.find_regex_match_count: int | None = None
        self.find_controller = webview.get_find_controller()
        self.find_controller.connect("found-text", self._on_find_found)
        self.find_controller.connect("failed-to-find-text", self._on_find_failed)
        self._create_bar(icon)
        self.update_actions()

    def _create_bar(self, icon: Callable[..., Gtk.Image]) -> None:
        self.find_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.find_bar.set_border_width(6)
        self.find_combo = Gtk.ComboBoxText.new_with_entry()
        self.find_combo.set_entry_text_column(0)
        self.find_entry = self.find_combo.get_child()
        self.find_entry.set_placeholder_text("Find in document")
        self.find_entry.connect("changed", self._on_find_changed)
        self.find_entry.connect("activate", self.next)
        self.find_entry.connect("key-press-event", self._on_find_key_press)

        find_options = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)

        self.find_regex_button = self._option_button(
            icon, FIND_REGEX_ICONS, "Regular expression"
        )
        self.find_regex_button.set_no_show_all(True)
        find_options.pack_start(self.find_regex_button, False, False, 0)

        self.find_case_button = self._option_button(icon, FIND_CASE_ICONS, "Case sensitive")
        find_options.pack_start(self.find_case_button, False, False, 0)

        self.find_whole_word_button = self._option_button(
            icon, FIND_WHOLE_WORD_ICONS, "Whole word"
        )
        self.find_whole_word_button.set_no_show_all(True)
        find_options.pack_start(self.find_whole_word_button, False, False, 0)

        self.find_wrap_button = self._option_button(icon, FIND_WRAP_ICONS, "Wrap")
        self.find_wrap_button.set_active(True)
        find_options.pack_start(self.find_wrap_button, False, False, 0)
        self.find_bar.pack_start(find_options, False, False, 0)
        self.find_bar.pack_start(self.find_combo, True, True, 0)

        self.find_status = Gtk.Label()
        self.find_bar.pack_start(self.find_status, False, False, 0)
        self.find_next_button = Gtk.Button(label="Next")
        self.find_next_button.set_size_request(80, -1)
        self.find_next_button.connect("clicked", self.next)
        self.find_bar.pack_start(self.find_next_button, False, False, 0)
        self.find_previous_button = Gtk.Button(label="Previous")
        self.find_previous_button.set_size_request(80, -1)
        self.find_previous_button.connect("clicked", self.previous)
        self.find_bar.pack_start(self.find_previous_button, False, False, 0)
        self.find_close_button = Gtk.Button.new_from_icon_name(
            "xsi-window-close-symbolic", Gtk.IconSize.BUTTON
        )
        self.find_close_button.set_tooltip_text("Close search")
        self.find_close_button.connect("clicked", self.close)
        self.find_bar.pack_start(self.find_close_button, False, False, 0)
        self.find_bar.show_all()
        self.find_bar.hide()
        self.find_bar.set_no_show_all(True)

    def _option_button(
        self, icon: Callable[..., Gtk.Image], names: tuple[str, ...], tooltip: str
    ) -> Gtk.ToggleButton:
        button = Gtk.ToggleButton()
        button.set_image(icon(self.webview.get_screen(), *names))
        button.set_tooltip_text(tooltip)
        button.connect("toggled", self._on_find_option_changed)
        return button

    def update_actions(self) -> None:
        """Synchronize search control sensitivity with the document state."""
        _, loaded, destroyed = self.context()
        available = loaded and not destroyed
        has_results = (
            available and not self.find_search_pending and self.find_match_count > 0
        )
        self.find_item.set_sensitive(available)
        self.find_next_item.set_sensitive(has_results)
        self.find_previous_item.set_sensitive(has_results)
        self.find_next_button.set_sensitive(has_results)
        self.find_previous_button.set_sensitive(has_results)

    def show(self, _item=None) -> None:
        """Show the search bar and focus its entry."""
        _, loaded, destroyed = self.context()
        if not loaded or destroyed:
            return
        self.find_bar.show()
        self.find_entry.grab_focus()
        self.find_entry.select_region(0, -1)

    def close(self, _widget=None) -> None:
        """Clear and hide search controls."""
        self._remember_find_query()
        self.stop()
        self.find_controller.search_finish()
        self.find_query = ""
        self.find_current_match = self.find_match_count = 0
        self.find_search_pending = False
        self.find_more_matches = False
        self.find_entry.set_text("")
        self.find_status.set_text("")
        self.find_bar.hide()
        self.update_actions()
        self.webview.grab_focus()

    def stop(self) -> None:
        """Cancel any queued search before destroying the view."""
        if self.find_search_source_id:
            GLib.source_remove(self.find_search_source_id)
            self.find_search_source_id = 0

    def document_reloading(self) -> None:
        """Clear stale matches before reloading the current document."""
        self.find_controller.search_finish()
        self.find_current_match = self.find_match_count = 0
        self.find_search_pending = False
        self.find_more_matches = False
        self.find_status.set_text("")
        self.update_actions()

    def _on_find_key_press(self, _entry, event) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _on_find_changed(self, entry: Gtk.Entry) -> None:
        _, loaded, _ = self.context()
        self.find_query = entry.get_text()
        self.find_current_match = self.find_match_count = 0
        self.find_regex_match_count = None
        self.find_search_pending = bool(self.find_query and loaded)
        self.find_more_matches = False
        self.stop()
        if not self.find_query or not loaded:
            self.find_controller.search_finish()
            self.find_search_pending = False
            self.find_status.set_text("")
        else:
            self.find_search_source_id = GLib.timeout_add(150, self._run_find_search)
        self.update_actions()

    def _on_find_option_changed(self, _button: Gtk.ToggleButton) -> None:
        if self.find_query:
            self.find_current_match = self.find_match_count = 0
            self.find_regex_match_count = None
            self.stop()
            self.find_search_pending = True
            self.find_search_source_id = GLib.timeout_add(150, self._run_find_search)
            self.update_actions()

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
        self.search_document()
        return False

    def search_document(self) -> None:
        """Search the current document, retaining the existing search options."""
        path, loaded, _ = self.context()
        if not self.find_query or not loaded:
            return
        self.stop()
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
            except re.error:
                self.find_search_pending = False
                self.find_status.set_text("Invalid regular expression")
                self.find_controller.search_finish()
                self.update_actions()
                return
            if path is not None:
                try:
                    text = path.read_text(encoding="utf-8")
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
                        self.update_actions()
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
        self.update_actions()

    def _on_find_failed(self, _controller) -> None:
        if self.find_query:
            self.find_current_match = self.find_match_count = 0
            self.find_search_pending = False
            self.find_more_matches = False
            self._show_find_position()
            self.update_actions()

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

    def next(self, _widget=None) -> None:
        """Move to the next match."""
        if self.find_entry.get_text() != self.find_query:
            self._on_find_changed(self.find_entry)
            self.search_document()
            return
        if self.find_search_source_id:
            self.search_document()
            return
        if self.find_query and self.find_match_count and not self.find_search_pending:
            self._remember_find_query()
            self.find_current_match = (
                self.find_current_match % self.find_match_count + 1
            )
            self.find_search_pending = True
            self._show_find_position()
            self.update_actions()
            self.find_controller.search_next()

    def previous(self, _widget=None) -> None:
        """Move to the previous match."""
        if self.find_entry.get_text() != self.find_query:
            self._on_find_changed(self.find_entry)
            self.search_document()
            return
        if self.find_search_source_id:
            self.search_document()
            return
        if self.find_query and self.find_match_count and not self.find_search_pending:
            self._remember_find_query()
            self.find_current_match = (
                self.find_current_match - 2
            ) % self.find_match_count + 1
            self.find_search_pending = True
            self._show_find_position()
            self.update_actions()
            self.find_controller.search_previous()
