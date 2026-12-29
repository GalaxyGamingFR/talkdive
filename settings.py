"""Your own settings, read from settings.json (not in the repo). settings.example.json shows every option."""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    with open(os.path.join(HERE, "settings.json"), encoding="utf-8-sig") as _f:
        _own = json.load(_f)
except FileNotFoundError:
    _own = {}


def reload():
    """Reload settings.json from disk."""
    global _own
    try:
        with open(os.path.join(HERE, "settings.json"), encoding="utf-8-sig") as f:
            _own = json.load(f)
    except FileNotFoundError:
        _own = {}
    return _own


def path(name, default=None):
    """A path from the settings, relative to this folder unless it is a full one. ~ is the home folder."""
    value = _own.get(name) or default
    return os.path.join(HERE, os.path.expanduser(value)) if value else None


def get(name, default=None):
    return _own.get(name, default)


def env_value(name, env_path=None):
    """Read KEY=VALUE from a .env file in the repo (or custom path), or None."""
    target = env_path or os.path.join(HERE, ".env")
    try:
        with open(target, encoding="utf-8-sig") as f:
            found = re.search(rf"^\s*{re.escape(name)}\s*=\s*[\"']?([^\s\"'#]+)", f.read(), re.M)
        return found[1] if found else None
    except OSError:
        return None


def secret(env_name, setting_key=None, env_path=None, include_environ=True):
    """Look up a key from settings.json, .env, or (optionally) process environment."""
    if setting_key:
        val = _own.get(setting_key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    from_file = env_value(env_name, env_path)
    if from_file:
        return from_file
    if include_environ:
        val = os.environ.get(env_name)
        if val and val.strip():
            return val.strip()
    return None


def anthropic_api_key(include_environ=None):
    """Return configured Anthropic API key, respecting auth_mode.

    In 'subscription' or 'gemini' mode returns None.
    In 'api_key'/'anthropic' mode checks settings.json, .env, and process environment.
    In 'auto' (default) checks settings.json and .env (and process env only if include_environ=True).
    """
    mode = str(_own.get("auth_mode") or "auto").lower()
    if mode in ("subscription", "gemini"):
        return None
    check_env = (mode in ("api_key", "anthropic")) if include_environ is None else include_environ
    return secret("ANTHROPIC_API_KEY", "anthropic_api_key", include_environ=check_env)


def anthropic_base_url():
    """Optional custom Anthropic-compatible API base URL."""
    return secret("ANTHROPIC_BASE_URL", "anthropic_base_url", include_environ=True)


def gemini_api_key(include_environ=None):
    """Return configured Google Gemini API key, respecting auth_mode."""
    mode = str(_own.get("auth_mode") or "auto").lower()
    if mode in ("subscription", "api_key", "anthropic"):
        return None
    check_env = (mode == "gemini") if include_environ is None else include_environ
    return secret("GEMINI_API_KEY", "gemini_api_key", include_environ=check_env) or (
        secret("GOOGLE_API_KEY", None, include_environ=check_env)
    )


def gemini_base_url():
    """Optional custom Gemini API base URL."""
    return secret("GEMINI_BASE_URL", "gemini_base_url", include_environ=True)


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
