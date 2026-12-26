"""Tests for Markdown rendering."""

# pylint: disable=protected-access

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mark2.api import HTMLDocument
from mark2gtk.render import RenderWorker, render_file


class RenderFileTests(unittest.TestCase):
    """Test rendering Markdown files."""

    def test_renders_mark2_extensions_and_relative_images(self):
        """Return HTML and the matching mark2 outline."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "document.md"
            path.write_text(
                "# Heading {role}`text`\n\n"
                "| A | B |\n| - | - |\n| 1 | 2 |\n\n![Image](images/a.png)\n",
                encoding="utf-8",
            )
            document = render_file(path)
        self.assertIn("<!DOCTYPE html>", document.html)
        self.assertIn("<table>", document.html)
        self.assertIn('src="images/a.png"', document.html)
        self.assertIn('<h1 id="toc_id_1">', document.html)
        self.assertEqual(document.headings, [(1, "Heading text", "toc_id_1")])

    def test_missing_and_invalid_files_raise(self):
        """Report missing files and invalid UTF-8 input."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "document.md"
            with self.assertRaises(FileNotFoundError):
                render_file(path)
            path.write_bytes(b"\xff")
            with self.assertRaises(UnicodeDecodeError):
                render_file(path)


class RenderWorkerTests(unittest.TestCase):
    """Test bounded background rendering."""

    def test_only_latest_pending_render_is_processed(self):
        """Replace queued requests without interrupting the active render."""
        first = Path("/tmp/first.md")
        started = threading.Event()
        release = threading.Event()
        completed = threading.Event()
        paths = []
        worker = RenderWorker()

        def render(path):
            paths.append(path)
            if path == first:
                started.set()
                if not release.wait(5):
                    raise TimeoutError("Test render was not released")
            return HTMLDocument("<html></html>", [])

        def finished(path, document, error):
            if path == Path("/tmp/latest.md") and document is not None and error is None:
                completed.set()

        try:
            with patch("mark2gtk.render.render_file", side_effect=render):
                worker.submit(first, finished)
                self.assertTrue(started.wait(5))
                worker.submit(Path("/tmp/skipped.md"), finished)
                worker.submit(Path("/tmp/latest.md"), finished)
                release.set()
                self.assertTrue(completed.wait(5))
                self.assertEqual(paths, [first, Path("/tmp/latest.md")])
        finally:
            release.set()
            worker.close()

    def test_close_discards_pending_work(self):
        """Stop the daemon after the active render without running queued work."""
        started = threading.Event()
        release = threading.Event()
        paths = []
        worker = RenderWorker()

        def render(path):
            paths.append(path)
            started.set()
            if not release.wait(5):
                raise TimeoutError("Test render was not released")
            return HTMLDocument("<html></html>", [])

        try:
            with patch("mark2gtk.render.render_file", side_effect=render):
                worker.submit(Path("/tmp/active.md"), lambda *_args: None)
                self.assertTrue(started.wait(5))
                worker.submit(Path("/tmp/pending.md"), lambda *_args: None)
                worker.close()
                release.set()
                worker._thread.join(timeout=5)
                self.assertFalse(worker._thread.is_alive())
                self.assertEqual(paths, [Path("/tmp/active.md")])
        finally:
            release.set()


if __name__ == "__main__":
    unittest.main()
