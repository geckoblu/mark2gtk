# mark2gtk

GTK 3 applications for Markdown, powered by [mark2](https://github.com/geckoblu/mark2).
The first application, `mark2view` (also available as `mark2viewer`), opens
Markdown files and renders them as HTML.
It supports opening another document, automatically reloading the current file
when it changes on disk, relative images, and opening links with the system's
default application. `mark2edit` is planned for a later phase and is not
included yet.

## Requirements

- Linux with GTK 3 and WebKitGTK 4.1
- Python 3.10 or later, PyGObject, `markdown-it-py`, and `mdit-py-plugins`
- mark2 installed for the system Python, or a checkout available on `PYTHONPATH`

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
links open using the system's configured default application. JavaScript is
disabled in the embedded viewer.

The View menu controls the menubar, toolbar, fullscreen mode, and document zoom.
The toolbar provides zoom out, zoom in, and original size controls.
Use Ctrl+Shift+M to restore a hidden menubar, Ctrl+Shift+T to toggle the
toolbar, F11 for fullscreen, Ctrl++ or Ctrl+- to zoom, and Ctrl+0 for Original
size (100% zoom). Side Pane is shown as unavailable until that component is
implemented.

Menubar and toolbar visibility is saved in `mark2view/settings.json` under
`XDG_CONFIG_HOME` (normally `~/.config`) and restored on the next launch.

If using a mark2 checkout instead, set `PYTHONPATH` to its `src` directory:

```sh
export PYTHONPATH="$(realpath ../mark2/src)${PYTHONPATH:+:$PYTHONPATH}"
```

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

With mark2 installed for system Python:

```sh
PYTHONPATH=src /usr/bin/python3 -m unittest discover -s tests
```

To lint the source and tests from the project root:

```sh
pylint src/ tests/
```

## License

GPL-3.0-only; see [LICENSE](LICENSE). mark2 is a separate project with its own
license.
