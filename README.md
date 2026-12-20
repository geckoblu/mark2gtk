# mark2gtk

GTK 3 applications for Markdown, powered by [mark2](https://github.com/geckoblu/mark2).
The first application, `mark2view`, opens Markdown files and renders them as HTML.
It supports opening another document, reloading the current file, relative images,
and opening links with the system's default application. `mark2edit` is planned
for a later phase and is not included yet.

## Requirements

- Linux with GTK 3 and WebKitGTK 4.1
- Python 3.10 or later, PyGObject, `markdown-it-py`, and `mdit-py-plugins`
- A checkout of mark2 (currently distributed as source, without Python package metadata)

On Linux Mint, install the system packages:

```sh
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 \
    python3-markdown-it python3-mdit-py-plugins python3-venv \
    python3-setuptools python3-wheel
```

Package availability can vary between Linux Mint releases. WebKitGTK 4.1 is
required; WebKitGTK 4.0 alone is not sufficient.

## Run from source

Set `MARK2_DIR` to the location of your mark2 checkout. For example, with
mark2 and mark2gtk in adjacent directories:

```sh
cd mark2gtk
export MARK2_DIR="$(realpath ../mark2)"
export PYTHONPATH="$MARK2_DIR/src:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
/usr/bin/python3 -m mark2gtk path/to/document.md
```

Omit the filename to open a document using the toolbar. Open external links
using the system's configured default application. JavaScript is disabled in
the embedded viewer.

To install the `mark2view` command in a virtual environment that can access
the system's GTK and Python packages:

```sh
/usr/bin/python3 -m venv --system-site-packages .venv
. .venv/bin/activate
python -m pip install --no-build-isolation --no-deps .
mark2view path/to/document.md
```

The mark2 source directory must still be on `PYTHONPATH` when running the
installed command. The virtual environment can be reused by activating it in
later sessions.

## Tests

With the same `PYTHONPATH` as above:

```sh
/usr/bin/python3 -m unittest discover -s tests
```

## License

GPL-3.0-only; see [LICENSE](LICENSE). mark2 is a separate project with its own
license.
