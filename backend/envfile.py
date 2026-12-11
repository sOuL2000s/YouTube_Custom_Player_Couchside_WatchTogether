"""Tiny ``.env`` reader (no dependency): lets people keep settings such as TURN keys in a file next to the project.

Real environment variables always win, so Render / Docker settings are never overridden by a stray file.
Looks for ``<project>/.env`` and ``<project>/backend/.env``. Lines look like ``KEY=value`` (optional quotes, ``#`` comments).
"""
import os
import re

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def parse(text):
    out = {}
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        m = _LINE.match(raw)
        if not m:
            continue
        key, val = m.group(1), m.group(2)
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].rstrip()
        out[key] = val
    return out


def load(paths=None, environ=None):
    """Read the files and fill in variables that are not set yet. Returns the names it set (never the values)."""
    environ = os.environ if environ is None else environ
    here = os.path.dirname(os.path.abspath(__file__))
    paths = paths or [os.path.join(os.path.dirname(here), ".env"), os.path.join(here, ".env")]
    names = []
    for path in paths:
        try:
            with open(path, encoding="utf-8-sig") as fh:
                values = parse(fh.read())
        except OSError:
            continue
        for k, v in values.items():
            if k not in environ:
                environ[k] = v
                names.append(k)
    return names
