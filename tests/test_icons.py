"""Tests for application and themed GTK icons."""

import unittest
from unittest.mock import Mock, patch

from mark2gtk.icons import Gtk, application_icon, menu_icon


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
            patch("mark2gtk.icons.Gtk.IconTheme.get_for_screen", return_value=theme),
            patch("mark2gtk.icons.Gtk.Image", return_value=image),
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
        with self.assertLogs("mark2gtk.icons", level="WARNING"):
            changed(theme)
        image.set_from_icon_name.assert_called_with(names[2], Gtk.IconSize.MENU)

        destroy = image.connect.call_args.args[1]
        destroy(image)
        theme.disconnect.assert_called_once_with(42)
