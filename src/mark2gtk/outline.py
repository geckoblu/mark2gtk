"""Document outline widget and per-document view state."""

import json
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # pylint: disable=wrong-import-position

from mark2gtk.view_state import OutlineState  # pylint: disable=wrong-import-position


class Outline:  # pylint: disable=too-many-instance-attributes
    """Display headings and preserve expansion, selection, and scroll."""

    def __init__(
        self,
        state: Callable[[], OutlineState],
        has_document: Callable[[], bool],
        schedule_save: Callable[[], None],
        navigate: Callable[[str], None],
    ):
        self.state = state
        self.has_document = has_document
        self.schedule_save = schedule_save
        self.navigate = navigate
        self.restoring = False
        self.scroll_pending = False

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        heading_label = Gtk.Label(label="Document Outline")
        heading_label.set_halign(Gtk.Align.START)
        heading_label.set_margin_left(8)
        heading_label.set_margin_right(8)
        heading_label.set_margin_top(6)
        heading_label.set_margin_bottom(6)
        self.widget.pack_start(heading_label, False, False, 0)

        self.store = Gtk.TreeStore(str, str, str)
        self.view = Gtk.TreeView(model=self.store)
        self.view.set_headers_visible(False)
        renderer = Gtk.CellRendererText()
        column = Gtk.TreeViewColumn("Heading", renderer, text=0)
        self.view.append_column(column)
        self.view.connect("row-activated", self._on_row_activated)
        self.view.connect("row-expanded", self._on_changed)
        self.view.connect("row-collapsed", self._on_changed)
        self.view.get_selection().connect("changed", self._on_changed)

        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.scroll.add(self.view)
        adjustment = self.scroll.get_vadjustment()
        adjustment.connect("changed", self._on_scroll_range)
        adjustment.connect("value-changed", self._on_scroll_changed)
        self.widget.pack_start(self.scroll, True, True, 0)
        self.widget.set_size_request(220, -1)

    def populate(self, headings: list[tuple[int, str, str]]) -> None:
        """Replace the outline tree and restore saved heading identities."""
        self.restoring = True
        self.scroll_pending = True
        self.store.clear()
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
            iter_heading = self.store.append(parent, (title, fragment, key))
            parents[level] = (iter_heading, lineage)
            for stale_level in list(parents):
                if stale_level > level:
                    del parents[stale_level]
        self._restore_state()
        self.restoring = False

    def capture(self) -> None:
        """Capture heading expansion, selection, and scroll into the current state."""
        if self.restoring or not self.has_document():
            return
        expanded = []

        def collect(model, path, tree_iter, _data):
            if self.view.row_expanded(path):
                expanded.append(model.get_value(tree_iter, 2))
            return False

        self.store.foreach(collect, None)
        state = self.state()
        state.expanded = expanded
        model, tree_iter = self.view.get_selection().get_selected()
        state.selected = model.get_value(tree_iter, 2) if tree_iter is not None else None
        if not self.scroll_pending:
            adjustment = self.scroll.get_vadjustment()
            extent = adjustment.get_upper() - adjustment.get_page_size()
            state.scroll = (
                max(0.0, min(1.0, adjustment.get_value() / extent))
                if extent > 0
                else 0.0
            )

    def _restore_state(self) -> None:
        paths = {}

        def collect(model, path, tree_iter, _data):
            paths[model.get_value(tree_iter, 2)] = path.copy()
            return False

        self.store.foreach(collect, None)
        state = self.state()
        for path in sorted(
            (paths[key] for key in state.expanded if key in paths),
            key=lambda path: path.get_depth(),
        ):
            self.view.expand_row(path, False)
        if state.selected in paths:
            self.view.get_selection().select_path(paths[state.selected])

    def _on_changed(self, *_args) -> None:
        if not self.restoring:
            self.capture()
            self.schedule_save()

    def restore_scroll(self) -> None:
        """Restore scroll against the current adjustment range."""
        adjustment = self.scroll.get_vadjustment()
        extent = max(0.0, adjustment.get_upper() - adjustment.get_page_size())
        adjustment.set_value(self.state().scroll * extent)

    def finish_scroll_restore(self) -> None:
        """Finish restoring scroll after the document is ready."""
        self.restore_scroll()
        self.scroll_pending = False

    def _on_scroll_range(self, _adjustment) -> None:
        if self.scroll_pending:
            self.restore_scroll()

    def _on_scroll_changed(self, _adjustment) -> None:
        if not self.restoring and not self.scroll_pending:
            self.capture()
            self.schedule_save()

    def _on_row_activated(self, _view: Gtk.TreeView, tree_path, _column) -> None:
        tree_iter = self.store.get_iter(tree_path)
        self.navigate(self.store.get_value(tree_iter, 1))
