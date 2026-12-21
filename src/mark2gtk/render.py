"""Render Markdown using the same configuration as mark2's HTML command."""

from contextlib import redirect_stdout
from io import StringIO
from html.parser import HTMLParser
from pathlib import Path
import re
import unicodedata

from markdown_it import MarkdownIt

try:
    from mark2.main import set_plugins
    from mark2.renderer.html import HTMLRenderer
except ModuleNotFoundError:
    set_plugins = None
    HTMLRenderer = None


def heading_slug(text: str) -> str:
    """Create a stable, URL-safe fragment from heading text."""
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^\w\s-]", "", normalized.lower())
    slug = re.sub(r"[-\s]+", "-", slug).strip("-")
    return slug or "heading"


def extract_headings(markdown: str) -> list[tuple[int, str, str]]:
    """Extract Markdown headings as (level, title, fragment) tuples."""
    parser = MarkdownIt("commonmark")
    headings = []
    counts = {}
    in_heading = False
    level = 1
    title_parts = []

    for token in parser.parse(markdown):
        if token.type == "heading_open":
            in_heading = True
            level = int(token.tag[1:])
            title_parts = []
        elif token.type == "inline" and in_heading:
            for child in token.children or ():
                if child.type in ("text", "code_inline"):
                    title_parts.append(child.content)
                elif child.type == "softbreak":
                    title_parts.append(" ")
                elif child.type == "image":
                    title_parts.append(child.content)
        elif token.type == "heading_close":
            title = "".join(title_parts).strip()
            base_slug = heading_slug(title)
            count = counts.get(base_slug, 0) + 1
            counts[base_slug] = count
            fragment = base_slug if count == 1 else f"{base_slug}-{count}"
            headings.append((level, title, fragment))
            in_heading = False

    return headings


def add_heading_fragments(html: str, headings: list[tuple[int, str, str]]) -> str:
    """Add matching fragment IDs to rendered heading elements."""
    heading_index = 0

    def add_id(match: re.Match) -> str:
        nonlocal heading_index
        tag = match.group(0)
        if heading_index >= len(headings):
            return tag
        fragment = headings[heading_index][2]
        heading_index += 1
        if re.search(r"\bid\s*=", tag, re.IGNORECASE):
            return tag
        return tag[:-1] + f' id="{fragment}">'

    return re.sub(r"<h[1-6]\b[^>]*>", add_id, html, flags=re.IGNORECASE)


class OutlineParser(HTMLParser):
    """Read heading titles and the actual IDs assigned by the renderer."""

    def __init__(self):
        super().__init__()
        self.headings: list[tuple[int, str, str]] = []
        self.level = 0
        self.fragment = ""
        self.title: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.level = int(tag[1])
            self.fragment = dict(attrs).get("id") or ""
            self.title = []
        elif tag == "img" and self.level:
            self.title.append(dict(attrs).get("alt") or "")

    def handle_data(self, data):
        if self.level:
            self.title.append(data)

    def handle_endtag(self, tag):
        if self.level and tag == f"h{self.level}":
            self.headings.append(
                (self.level, "".join(self.title).strip(), self.fragment)
            )
            self.level = 0


def render_file(path: Path) -> str:
    """Convert a UTF-8 Markdown file into an HTML document."""
    markdown = path.read_text(encoding="utf-8")
    if HTMLRenderer is None:
        parser = MarkdownIt("commonmark").enable("table")
        body = parser.render(markdown)
        html = f"<!DOCTYPE html>\n<html><body>\n{body}</body></html>\n"
    else:
        parser = MarkdownIt("commonmark", renderer_cls=HTMLRenderer)
        set_plugins(parser, output_format="html")
        output = StringIO()
        with redirect_stdout(output):
            parser.render(markdown, env={"output_filename": "-"})
        html = output.getvalue()
    return add_heading_fragments(html, extract_headings(markdown))
