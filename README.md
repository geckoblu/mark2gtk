# mark2gtk

GTK 3 applications for Markdown, powered by [mark2](https://github.com/geckoblu/mark2).
The first application, `mark2view` (also available as `mark2viewer`), opens
Markdown files and renders them as HTML.
It supports opening another document, automatically reloading the current file
when it changes on disk, relative images, and opening links with the system's
default application. `mark2edit` is planned for a later phase and is not
included yet.

File reading and Markdown rendering run in a background worker so the GTK
interface remains responsive. If another document is opened or the file changes
again, outdated render results are discarded.

## Requirements

- Linux with GTK 3 and WebKitGTK 4.1
- Python 3.10 or later, PyGObject, `markdown-it-py`, and `mdit-py-plugins`
- mark2 0.2.0 or later installed for the system Python, or a compatible
  checkout available on `PYTHONPATH`

On Linux Mint, install the system packages:

```sh
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 \
    python3-markdown-it python3-mdit-py-plugins python3-venv \
    python3-setuptools python3-wheel
```

Package availability can vary between Linux Mint releases. WebKitGTK 4.1 is
required; WebKitGTK 4.0 alone is not sufficient.

## Run from source

With the mark2 Debian package installed, run:

```sh
cd mark2gtk
./src/mark2viewer path/to/document.md
```

Omit the filename to open a document using File > Open. Menu icons prefer XApp
symbolic icons, then standard symbolic icons, then regular theme icons. External
links open using the system's configured default application. Document JavaScript
is disabled; the viewer uses its own isolated script to read and restore scrolling.
File > Recents lists the ten most recently opened documents and is saved in
`mark2view/settings.json` alongside the view preferences.

The View menu controls the menubar, toolbar, side pane, fullscreen mode, and document zoom.
The left side pane shows the document heading hierarchy. Activate a heading to
jump to it in the document. The toolbar provides a side-pane toggle at the far
left, plus zoom out, zoom in, and original size controls.
Use Ctrl+Shift+M to restore a hidden menubar, Ctrl+Shift+T to toggle the
toolbar, F11 for fullscreen, Ctrl++ or Ctrl+- to zoom, and Ctrl+0 for Original
size (100% zoom). F9 toggles the Side Pane. The Edit menu searches the open
document: Ctrl+F opens the search bar below the document, Ctrl+G finds the next
match, and Ctrl+Shift+G finds the previous match. The search bar shows the
current result and total (for example, `2 of 5`), and its dropdown keeps previous
queries for the current viewer session.

Menubar and toolbar visibility is saved in `mark2view/settings.json` under
`XDG_CONFIG_HOME` (normally `~/.config`) and restored on the next launch.
Document view state is cached per resolved document path in
`mark2view/view-state.json` under `XDG_CACHE_HOME` (normally `~/.cache`):

- Side-pane visibility and width, expanded headings, selected heading, and outline
  scroll position.
- Document zoom and reading position.
- Normal window position and size, maximized state, and fullscreen state.

When reopening or switching documents, the viewer restores the window and outline
before restoring document scrolling. A loading placeholder covers the document
until its reading position has been restored; on an error or timeout the document
is shown anyway. Normal geometry is kept separately so leaving
fullscreen or maximized mode returns to the saved normal window.
At startup, saved geometry and window modes are requested before showing the
window. On composited desktops the window remains transparent until document
scrolling has also been restored, avoiding visible intermediate states. An error
or a startup timeout reveals the window rather than leaving it invisible.
Heading identities use titles and ancestry rather than row numbers; unrelated
heading insertions do not shift selection, and removed or renamed headings are
ignored. Entries written by older versions remain readable.
Window placement is best effort: the window manager may override position or
size (especially under Wayland). Saved geometry is constrained to the available
monitor work area when the display layout changes.
Reading position is stored as a fraction of the scrollable height and restored
after loading, so it is approximate if the document content changes.
Updates are debounced while viewing and flushed when switching documents or
closing the window. Each save retains the 1,000 most recently used documents;
unavailable files are not removed just because a removable drive is disconnected.
New documents, moved or renamed files, and documents whose cached state has been
removed start with a visible side pane, 100% zoom, and the top of the document.
Deleting the cache never changes Markdown files or application preferences.

If using a mark2 checkout instead, set `PYTHONPATH` to its `src` directory:

```sh
export PYTHONPATH="$(realpath ../mark2/src)${PYTHONPATH:+:$PYTHONPATH}"
```

For development, use a sibling `../mark2` checkout so changes to mark2 are
available to the viewer and its tests immediately. The local VS Code launch
configuration uses this checkout with `/usr/bin/python3`. The search bar and
its WebKit search controller are implemented in `src/mark2gtk/search.py`; the
document outline is implemented in `src/mark2gtk/outline.py`. Document render
requests and file monitoring are coordinated by `src/mark2gtk/document.py`,
using the background worker in `src/mark2gtk/render.py`. Window geometry and
mode restoration are handled by `src/mark2gtk/window_geometry.py`. Application
and themed icons are managed by `src/mark2gtk/icons.py`.

To install the `mark2view` and `mark2viewer` commands in a virtual environment
that can access the system's GTK and Python packages:

```sh
/usr/bin/python3 -m venv --system-site-packages .venv
. .venv/bin/activate
python -m pip install --no-build-isolation --no-deps .
mark2view path/to/document.md
```

The virtual environment can be reused by activating it in later sessions. If
using a mark2 checkout, its source directory must still be on `PYTHONPATH`.

## Tests

With the sibling mark2 checkout:

```sh
PYTHONPATH=src:../mark2/src /usr/bin/python3 -m unittest discover -s tests
```

To lint the source and tests from the project root:

```sh
pylint src/ tests/
```

## License

GPL-3.0-only; see [LICENSE](LICENSE). mark2 is a separate project with its own
license.
