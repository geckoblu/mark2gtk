import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mark2gtk.viewer import Viewer, WebKit2


class ViewerTests(unittest.TestCase):
    def test_open_uses_file_uri_and_enables_reload(self):
        window = Mock()
        path = Path("/tmp/markdown document.md")
        with patch("mark2gtk.viewer.render_file", return_value="<html></html>"):
            Viewer.open_path(window, path)
        self.assertEqual(window.path, path)
        window.webview.load_html.assert_called_once_with("<html></html>", path.as_uri())
        window.reload_button.set_sensitive.assert_called_once_with(True)

    def test_failed_open_preserves_document(self):
        window = Mock()
        window.path = Path("/tmp/existing.md")
        with patch("mark2gtk.viewer.render_file", side_effect=OSError("unreadable")):
            with self.assertLogs("mark2gtk.viewer", level="ERROR"):
                Viewer.open_path(window, Path("/tmp/missing.md"))
        self.assertEqual(window.path, Path("/tmp/existing.md"))
        window.webview.load_html.assert_not_called()
        window.show_error.assert_called_once()

    def test_fragment_stays_in_document_and_other_links_open_externally(self):
        window = Mock()
        window.path = Path("/tmp/document.md")
        decision = Mock()
        action = decision.get_navigation_action.return_value
        action.get_navigation_type.return_value = WebKit2.NavigationType.LINK_CLICKED
        request = action.get_request.return_value
        request.get_uri.return_value = window.path.as_uri() + "#heading"

        with patch("mark2gtk.viewer.Gtk.show_uri_on_window") as open_uri:
            result = Viewer.on_decide_policy(
                window, None, decision, WebKit2.PolicyDecisionType.NAVIGATION_ACTION
            )
            self.assertFalse(result)
            decision.ignore.assert_not_called()
            open_uri.assert_not_called()

            request.get_uri.return_value = "https://example.com/"
            result = Viewer.on_decide_policy(
                window, None, decision, WebKit2.PolicyDecisionType.NAVIGATION_ACTION
            )
            self.assertTrue(result)
            decision.ignore.assert_called_once()
            open_uri.assert_called_once()


if __name__ == "__main__":
    unittest.main()
