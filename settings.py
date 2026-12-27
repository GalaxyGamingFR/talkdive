"""Your own settings, read from settings.json (not in the repo). settings.example.json shows every option."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    with open(os.path.join(HERE, "settings.json"), encoding="utf-8-sig") as _f:
        _own = json.load(_f)
except FileNotFoundError:
    _own = {}


def path(name, default=None):
    """A path from the settings, relative to this folder unless it is a full one. ~ is the home folder."""
    value = _own.get(name, default)
    return os.path.join(HERE, os.path.expanduser(value)) if value else None


def get(name, default=None):
    return _own.get(name, default)


def prompt():
    """JARVIS.md, plus JARVIS.local.md if there is one: your name, projects, words that get misheard."""
    text = ""
    for name in ("JARVIS.md", *(["JARVIS.mac.md"] if sys.platform == "darwin" else []), "JARVIS.local.md"):
        try:
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                text += f.read().strip() + "\n\n"
        except FileNotFoundError:
            if name == "JARVIS.md":
                raise
    return text
