"""Document rendering requests and file monitoring."""

import logging
from pathlib import Path
from typing import Callable, Protocol

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # pylint: disable=wrong-import-position

from mark2.api import HTMLDocument  # pylint: disable=wrong-import-position
from mark2gtk.render import RenderWorker  # pylint: disable=wrong-import-position

LOG = logging.getLogger(__name__)


class DocumentHost(Protocol):  # pylint: disable=too-few-public-methods
    """Viewer operations required to present rendered documents."""

    path: Path | None
    destroyed: bool
    close_pending: bool

    def _prepare_document_open(self) -> None: ...

    def _capture_position(self, completed: Callable[[], None] | None = None) -> None: ...

    def _display_document(self, path: Path, document: HTMLDocument) -> None: ...

    def _reload_document(self, path: Path, document: HTMLDocument) -> None: ...

    def _handle_document_open_failure(self) -> None: ...

    def show_error(self, message: str, detail: str) -> None:
        """Report a document or file-monitor error."""


class Document:  # pylint: disable=too-many-instance-attributes
    """Coordinate asynchronous rendering and directory monitoring."""

    def __init__(self, host: DocumentHost):
        self.host = host
        self.worker = RenderWorker()
        self.file_monitor = self.pending_file_monitor = None
        self.pending_file_changed = False
        self.reload_source_id = 0
        self.open_request = self.displayed_request = self.render_request = 0
        self.reload_after_open = False

    def open_path(self, path: Path) -> None:
        """Queue a document and start monitoring changes during rendering."""
        if self.host.destroyed or self.host.close_pending:
            return
        self.host._prepare_document_open()  # pylint: disable=protected-access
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
            GLib.idle_add(self._render_finished, resolved, document, error, request)

        self.worker.submit(path, finished)

    def _render_finished(
        self,
        path: Path,
        document: HTMLDocument | None,
        error: Exception | None,
        request: tuple[int, int, bool],
    ) -> bool:
        render_request, open_request, opening = request
        if (
            self.host.destroyed
            or self.host.close_pending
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
                self.host._handle_document_open_failure()  # pylint: disable=protected-access
                if self.reload_after_open:
                    self.reload_after_open = False
                    self.schedule_reload()
            self.host.show_error(f"Could not {action} the Markdown document.", str(error))
            return False
        if document is None:
            raise RuntimeError("Render worker returned no document or error")

        def display() -> None:
            if (
                self.host.destroyed
                or self.host.close_pending
                or render_request != self.render_request
                or open_request != self.open_request
            ):
                return
            if opening:
                self._stop_watching()
                self.displayed_request = self.open_request
                self.reload_after_open = False
                self.host._display_document(path, document)  # pylint: disable=protected-access
            elif self.host.path == path:
                self.host._reload_document(path, document)  # pylint: disable=protected-access

        self.host._capture_position(display)  # pylint: disable=protected-access
        return False

    def activate_monitor(self, path: Path) -> bool:
        """Adopt the pending monitor after a document becomes current."""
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
                self.host.show_error("Could not monitor the Markdown document.", str(error))
        return changed_while_opening

    def _stop_watching(self) -> None:
        if self.file_monitor is not None:
            self.file_monitor.cancel()
            self.file_monitor = None
        if self.reload_source_id:
            GLib.source_remove(self.reload_source_id)
            self.reload_source_id = 0

    def on_file_changed(self, _monitor, file, other_file, _event_type) -> None:
        """Schedule a reload when the current document changes."""
        if self.host.path is None:
            return
        changed_paths = {file.get_path()}
        if other_file is not None:
            changed_paths.add(other_file.get_path())
        if str(self.host.path) not in changed_paths:
            return
        if self.displayed_request != self.open_request:
            self.reload_after_open = True
            return
        self.render_request += 1
        self.schedule_reload()

    def schedule_reload(self) -> None:
        """Debounce file changes before requesting a fresh render."""
        if self.reload_source_id:
            GLib.source_remove(self.reload_source_id)
        self.reload_source_id = GLib.timeout_add(150, self.reload_modified_file)

    def reload_modified_file(self) -> bool:
        """Reload the current file unless a document switch is pending."""
        self.reload_source_id = 0
        if (
            self.host.path is None
            or self.displayed_request != self.open_request
            or self.host.destroyed
            or self.host.close_pending
        ):
            return False
        self._request_render(self.host.path, opening=False)
        return False

    def close(self) -> None:
        """Stop the worker, file monitors, and reload timer."""
        self.worker.close()
        self._stop_pending_monitor()
        self._stop_watching()
