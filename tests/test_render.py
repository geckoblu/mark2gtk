"""Tests for Markdown rendering."""

import tempfile
import unittest
from pathlib import Path

from mark2gtk.render import render_file


class RenderFileTests(unittest.TestCase):
    """Test rendering Markdown files."""

    def test_renders_mark2_extensions_and_relative_images(self):
        """Render mark2 extensions and retain relative image paths."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "document.md"
            path.write_text(
                "# Heading\n\n| A | B |\n| - | - |\n| 1 | 2 |\n\n![Image](images/a.png)\n",
                encoding="utf-8",
            )
            html = render_file(path)
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("<table>", html)
        self.assertIn('src="images/a.png"', html)
        self.assertIn("Heading", html)

    def test_missing_and_invalid_files_raise(self):
        """Report missing files and invalid UTF-8 input."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "document.md"
            with self.assertRaises(FileNotFoundError):
                render_file(path)
            path.write_bytes(b"\xff")
            with self.assertRaises(UnicodeDecodeError):
                render_file(path)


if __name__ == "__main__":
    unittest.main()
