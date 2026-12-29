"""Verified dictation into any focused app with clipboard safety and local history.

Locks onto the window that was active when dictation began, highlights the focused text field,
pastes via a clipboard transaction (restoring the user's original clipboard after paste), and
falls back to keeping the text on the clipboard plus local history if the window changed or
insertion could not be confirmed.
"""
import json, os, re, sys, time
import overlay, pc, settings, system, tools

HERE = os.path.dirname(os.path.abspath(__file__))
HISTORY_FILE = os.path.join(HERE, "dictations.jsonl")
MAX_HISTORY = 200
PASTE = "cmd+v" if sys.platform == "darwin" else "ctrl+v"


class History:
    """Bounded local JSONL history of dictated text (stays on this PC)."""

    def __init__(self, path=HISTORY_FILE, limit=MAX_HISTORY):
        self.path, self.limit = path, limit

    def add(self, text, app="", inserted=True):
        entry = {"ts": round(time.time(), 2), "text": text, "app": app, "inserted": bool(inserted)}
        rows = self.recent(self.limit - 1)
        rows.append(entry)
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                for row in rows[-self.limit:]:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
            os.replace(tmp, self.path)
        except OSError:
            pass
        return entry

    def recent(self, n=20):
        try:
            with open(self.path, encoding="utf-8") as f:
                rows = [json.loads(line) for line in f if line.strip()]
            return rows[-n:] if n else rows
        except (OSError, ValueError):
            return []

    def latest(self):
        rows = self.recent(1)
        return rows[-1] if rows else None


def apply_dictionary(text, mapping=None):
    """Apply custom word/snippet replacements from settings.json (`dictionary`) before pasting."""
    rules = settings.get("dictionary") if mapping is None else mapping
    if not isinstance(rules, dict) or not rules:
        return text
    out = text
    for spoken, replacement in sorted(rules.items(), key=lambda kv: -len(str(kv[0]))):
        src = str(spoken or "").strip()
        if not src:
            continue
        out = re.sub(rf"(?i)\b{re.escape(src)}\b", lambda _, r=str(replacement): r, out)
    return out


def insert(text, target=None, history=None, delay=0.18, dictionary=None):
    """Paste `text` into the focused app while preserving the user's clipboard and window lock.

    Returns {"inserted": bool, "kept_in_clipboard": bool, "app": str, "reason": str}.
    """
    text = apply_dictionary(str(text or "").strip(), dictionary)
    if not text:
        return {"inserted": False, "kept_in_clipboard": False, "app": "", "reason": "empty"}
    hist = history or History()
    front_now = pc.front()
    locked = target or front_now
    app = pc.process_name(locked[1]) if locked and locked[1] else ""
    before_clip = system.clipboard_get()

    def fallback(reason):
        system.clipboard_set(text)
        hist.add(text, app=app, inserted=False)
        overlay.focus_box(None)
        overlay.show("done", "Copied to clipboard")
        return {"inserted": False, "kept_in_clipboard": True, "app": app, "reason": reason}

    # Respect anti-cheat and blocked terminal/T3 Code guards.
    try:
        tools.check_game()
        if app.startswith(tools.NO_TYPING) or pc.title(locked[0]) == "Run":
            return fallback("blocked_app")
    except ValueError as e:
        return fallback(str(e))

    # Window lock: never paste if the user switched windows while speaking.
    if pc.front()[1] != locked[1]:
        return fallback("focus_changed")

    rect = system.focused_rect() if hasattr(system, "focused_rect") else None
    if rect:
        overlay.focus_box(rect, "cyan", 3)
    overlay.show("dictating", text)

    if not system.clipboard_set(text):
        hist.add(text, app=app, inserted=False)
        overlay.focus_box(None)
        return {"inserted": False, "kept_in_clipboard": False, "app": app, "reason": "clipboard_busy"}

    if pc.front()[1] != locked[1]:
        return fallback("focus_changed")

    try:
        pc.key(PASTE)
        pc.done()
    except (SystemExit, OSError, ValueError) as e:
        return fallback(str(e))

    time.sleep(delay)
    stayed = pc.front()[1] == locked[1]
    if stayed and before_clip is not None:
        system.clipboard_set(before_clip)
    elif not stayed:
        # Focus shifted mid-paste: leave text on clipboard as safety net.
        hist.add(text, app=app, inserted=False)
        overlay.focus_box(None)
        overlay.show("done", "Copied to clipboard")
        return {"inserted": False, "kept_in_clipboard": True, "app": app, "reason": "focus_changed_after_paste"}

    hist.add(text, app=app, inserted=True)
    overlay.focus_box(None)
    overlay.show("done", "Dictated")
    return {"inserted": True, "kept_in_clipboard": False, "app": app, "reason": "ok"}
