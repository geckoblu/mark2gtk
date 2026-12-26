"""Application and themed GTK icons."""

import logging
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # pylint: disable=wrong-import-position

LOG = logging.getLogger(__name__)

ZOOM_IN_ICONS = ("xsi-zoom-in-symbolic", "zoom-in-symbolic", "zoom-in")
ZOOM_OUT_ICONS = ("xsi-zoom-out-symbolic", "zoom-out-symbolic", "zoom-out")
ZOOM_ORIGINAL_ICONS = (
    "xsi-zoom-original-symbolic",
    "zoom-original-symbolic",
    "zoom-original",
)
SIDE_PANE_ICONS = (
    "xsi-sidebar-show-symbolic",
    "view-sidebar-symbolic",
    "sidebar-show-symbolic",
    "pane-show-symbolic",
    "view-list-tree-symbolic",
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
