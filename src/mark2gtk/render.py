"""Render Markdown using the same configuration as mark2's HTML command."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from markdown_it import MarkdownIt
from mark2.main import set_plugins
from mark2.renderer.html import HTMLRenderer


def render_file(path: Path) -> str:
    """Convert a UTF-8 Markdown file into an HTML document."""
    markdown = path.read_text(encoding="utf-8")
    parser = MarkdownIt("commonmark", renderer_cls=HTMLRenderer)
    set_plugins(parser, output_format="html")
    output = StringIO()
    with redirect_stdout(output):
        parser.render(markdown, env={"output_filename": "-"})
    return output.getvalue()
