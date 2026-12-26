"""Capture and restore per-document GTK window geometry."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib  # pylint: disable=wrong-import-position

if TYPE_CHECKING:
    from mark2gtk.viewer import Viewer

LOG = logging.getLogger(__name__)


class WindowGeometry:
    """Coordinate window-manager geometry and mode transitions."""

    def __init__(self, window: Viewer):
        self.window = window
        self.restore_source_id = 0
        self.geometry_source_id = 0
        self.restore_phase = None
        self.restore_deadline = 0
        self.configure_time = 0

    def on_window_state(self, event) -> None:
        """Record window-manager modes when not restoring a document."""
        window = self.window
        if window.path is not None and self.restore_phase is None:
            window.document_state.window.maximized = bool(
                event.new_window_state & Gdk.WindowState.MAXIMIZED
            )
            window.document_state.window.fullscreen = bool(
                event.new_window_state & Gdk.WindowState.FULLSCREEN
            )
            window._schedule_state_save()  # pylint: disable=protected-access

    def on_configure(self, _window, _event) -> bool:
        """Debounce geometry snapshots while the window is being moved or resized."""
        self.configure_time = GLib.get_monotonic_time()
        if self.restore_phase is None and not self.window.close_pending:
            if self.geometry_source_id:
                GLib.source_remove(self.geometry_source_id)
            self.geometry_source_id = GLib.timeout_add(150, self._finish_configure)
            self.window._schedule_state_save()  # pylint: disable=protected-access
        return False

    def _finish_configure(self) -> bool:
        self.geometry_source_id = 0
        self.capture()
        return False

    def capture(self) -> None:
        """Record normal geometry without losing it in maximized or fullscreen mode."""
        window = self.window
        if window.path is None or self.restore_phase is not None or window.destroyed:
            return
        gdk_window = window.get_window()
        if gdk_window is None:
            return
        flags = gdk_window.get_state()
        state = window.document_state.window
        state.maximized = bool(flags & Gdk.WindowState.MAXIMIZED)
        state.fullscreen = bool(flags & Gdk.WindowState.FULLSCREEN)
        if not (state.maximized or state.fullscreen):
            state.width, state.height = window.get_size()
            state.x, state.y = window.get_position()

    def restore(self) -> None:
        """Restore normal geometry before requesting maximized/fullscreen modes."""
        window = self.window
        if self.restore_source_id:
            GLib.source_remove(self.restore_source_id)
        self.restore_phase = "normal"
        self.restore_deadline = GLib.get_monotonic_time() + 5_000_000
        if not window.get_mapped():
            window._prepare_initial_presentation()  # pylint: disable=protected-access
            window.realize()
            self.apply_normal_geometry()
            window.content.set_position(window.document_state.pane_width)
            self.configure_time = GLib.get_monotonic_time()
            self.restore_phase = "mode"
            if window.document_state.window.maximized:
                window.maximize()
            if window.document_state.window.fullscreen:
                window.fullscreen()
        else:
            window.unfullscreen()
            window.unmaximize()
        self.restore_source_id = GLib.timeout_add(50, self._restore_step)

    def _restore_step(self) -> bool:
        window = self.window
        state = window.document_state.window
        now = GLib.get_monotonic_time()
        gdk_window = window.get_window()
        if window.destroyed or gdk_window is None:
            self.restore_source_id = 0
            self.restore_phase = None
            return False
        flags = gdk_window.get_state()
        modes = Gdk.WindowState.FULLSCREEN | Gdk.WindowState.MAXIMIZED
        if self.restore_phase == "normal" and not flags & modes:
            self.apply_normal_geometry()
            self.configure_time = now
            self.restore_phase = "geometry"
        elif now - self.configure_time >= 150_000:
            if self.restore_phase == "geometry":
                window.content.set_position(
                    min(
                        window.document_state.pane_width,
                        window.content.get_property("max-position"),
                    )
                )
                if state.maximized:
                    window.maximize()
                if state.fullscreen:
                    window.fullscreen()
                self.configure_time = now
                self.restore_phase = "mode"
            elif bool(flags & Gdk.WindowState.FULLSCREEN) == state.fullscreen and (
                state.fullscreen
                or bool(flags & Gdk.WindowState.MAXIMIZED) == state.maximized
            ):
                self._finish_restore()
                return False
        if now >= self.restore_deadline:
            LOG.warning("The window manager did not finish restoring document geometry")
            self._finish_restore()
            return False
        return True

    def apply_normal_geometry(self) -> None:
        """Keep saved geometry inside the available monitor work area."""
        window = self.window
        state = window.document_state.window
        display = window.get_display()
        monitor = (
            display.get_monitor_at_point(state.x, state.y)
            if state.x is not None
            else display.get_monitor_at_window(window.get_window())
        )
        if monitor is None:
            LOG.warning("No monitor available to constrain saved window geometry")
            window.resize(state.width, state.height)
            if state.x is not None:
                window.move(state.x, state.y)
            return
        area = monitor.get_workarea()
        width, height = min(state.width, area.width), min(state.height, area.height)
        window.resize(width, height)
        if state.x is not None:
            window.move(
                max(area.x, min(state.x, area.x + area.width - width)),
                max(area.y, min(state.y, area.y + area.height - height)),
            )

    def _finish_restore(self) -> None:
        self.restore_source_id = 0
        self.restore_phase = None
        self.capture()
        self.window._window_restore_finished()  # pylint: disable=protected-access

    def close(self) -> None:
        """Cancel pending geometry and restore callbacks."""
        if self.geometry_source_id:
            GLib.source_remove(self.geometry_source_id)
            self.geometry_source_id = 0
        if self.restore_source_id:
            GLib.source_remove(self.restore_source_id)
            self.restore_source_id = 0
