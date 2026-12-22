"""Render Markdown using mark2."""

from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from typing import Callable

from mark2.api import HTMLDocument, render_html


def render_file(path: Path) -> HTMLDocument:
    """Convert a UTF-8 Markdown file into an HTML document and outline."""
    return render_html(path.read_text(encoding="utf-8"))


RenderCallback = Callable[[Path, HTMLDocument | None, Exception | None], None]


class RenderWorker:
    """Render one file at a time, retaining only the latest pending request."""

    def __init__(self) -> None:
        self._queue: Queue[tuple[Path, RenderCallback] | None] = Queue(maxsize=1)
        self._thread = Thread(target=self._run, name="mark2-render", daemon=True)
        self._thread.start()

    def _replace_pending(self, item: tuple[Path, RenderCallback] | None) -> None:
        try:
            self._queue.get_nowait()
        except Empty:
            pass
        self._queue.put_nowait(item)

    def submit(self, path: Path, callback: RenderCallback) -> None:
        """Queue a render, replacing any request not yet started."""
        self._replace_pending((path, callback))

    def close(self) -> None:
        """Discard queued work and stop after the current render."""
        self._replace_pending(None)

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            path, callback = item
            try:
                path = path.expanduser().resolve()
                document = render_file(path)
            except Exception as error:  # pylint: disable=broad-exception-caught
                callback(path, None, error)
            else:
                callback(path, document, None)
