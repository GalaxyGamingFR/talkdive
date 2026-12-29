"""What Jarvis shows on screen: a glowing orb with a caption, a glow around the mouse, and drawings.

Nothing here takes focus, clicks pass through, and none of it appears in screenshots (so Claude sees the
real screen). Any process can call show() and draw(): they write small files that the listener's thread
picks up. While the orb is up, Esc twice within a second ends the Jarvis session. The orb stays up for as long
as the session lasts, so that nobody is muted without seeing it.
"""
import json, math, os, subprocess, sys, threading, time
import system

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS = os.path.join(HERE, "status.txt")
DRAW = os.path.join(HERE, "draw.json")
FOCUS = os.path.join(HERE, "focus.json")
STOP = os.path.join(HERE, "STOP")
STAYS = {"listening": 200, "working": 25, "ask": 120, "dictating": 60, "done": 4}  # seconds without news before the orb hides
COLORS = {
    "listening": ((255, 120, 90), (255, 190, 120)),
    "working": ((217, 119, 87), (250, 160, 200)),
    "ask": ((245, 145, 35), (255, 215, 100)),
    "dictating": ((70, 195, 220), (145, 245, 200)),
    "done": ((90, 190, 120), (170, 235, 170)),
}
CARD_STYLE = {
    "ask": ((34, 24, 14), (245, 158, 11)),
    "dictating": ((16, 30, 34), (75, 205, 225)),
    "done": ((24, 28, 25), (48, 164, 108)),
}
NAMED = {"orange": "#d97757", "red": "#e5484d", "green": "#30a46c", "blue": "#3e8ff0", "yellow": "#ffd43b",
         "cyan": "#4bc8dc", "amber": "#f59e0b", "white": "#ffffff", "black": "#1c1b1a", "purple": "#8e6fd8"}
ORB, FRAMES, FPS = 84, 36, 24
session = False             # a Jarvis session is on, see set_session()
ended = threading.Event()   # Esc was pressed twice


def show(kind, text):
    """kind is listening, working or done; empty text hides the orb. Safe to call from any process."""
    try:
        with open(STATUS, "w", encoding="utf-8") as f:
            f.write(kind + "\n" + " ".join(text.split()))
    except OSError:
        pass


def draw(area, items, seconds):
    """Replace what is drawn on the monitor `area` (left, top, width, height); coordinates are physical pixels."""
    with open(DRAW + ".new", "w", encoding="utf-8") as f:
        json.dump({"area": area, "items": items, "until": time.time() + seconds}, f)
    os.replace(DRAW + ".new", DRAW)


def focus_box(rect, color="cyan", seconds=4):
    """Draw a soft glowing border around a focused text field (left, top, right, bottom), or clear with None."""
    try:
        payload = {"rect": list(rect), "color": color, "until": time.time() + seconds} if rect else {"rect": None, "until": 0}
        with open(FOCUS + ".new", "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(FOCUS + ".new", FOCUS)
    except OSError:
        pass


def point(x, y, label):
    draw([0, 0, *system.main_size()], [{"kind": "ring", "x": x, "y": y}, {"kind": "label", "x": x, "y": y + 62, "text": label}], 6)


def orb_frames(colors):
    """A soft ball of drifting light that loops."""
    import numpy as np
    from PIL import Image
    axis = np.linspace(-1, 1, ORB)
    x, y = np.meshgrid(axis, axis)
    r = np.hypot(x, y)
    out = []
    for n in range(FRAMES):
        t = 2 * math.pi * n / FRAMES
        light = np.zeros_like(r)
        for k in range(4):
            cx, cy = 0.27 * math.cos(t + k * 1.7), 0.27 * math.sin(t * (1 if k % 2 else -1) + k * 2.4)
            light += np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / 0.045)
        light = np.clip(light / 1.6, 0, 1)
        ball = 1 / (1 + np.exp((r - 0.52) * 26))
        glow = 0.5 * np.exp(-((np.clip(r - 0.45, 0, None)) / 0.2) ** 2) * (0.8 + 0.2 * math.sin(t))
        edge = np.clip((1 - r) / 0.15, 0, 1)
        rgba = np.empty((ORB, ORB, 4))
        for c in range(3):
            rgba[..., c] = colors[0][c] * (1 - light) + (0.45 * colors[1][c] + 140) * light
        rgba[..., 3] = 255 * np.clip(np.maximum(ball * 0.96, glow), 0, 1) * edge
        out.append(Image.fromarray(np.clip(rgba, 0, 255).astype("u1"), "RGBA"))
    return out


def font(size, bold=False):
    from PIL import ImageFont
    return ImageFont.truetype(system.BOLD if bold else system.FONT, size)


def shade(color):
    from PIL import ImageColor
    try:
        return ImageColor.getrgb(NAMED.get(str(color).lower(), color))[:3]
    except (ValueError, AttributeError):
        return ImageColor.getrgb(NAMED["orange"])


def pill(text, size=17, fill=(28, 27, 26), widest=620, bold=False, border=None):
    """Text on a rounded background, wrapped."""
    from PIL import Image, ImageDraw
    f, lines = font(size, bold), [""]
    for word in text.split():
        longer = (lines[-1] + " " + word).strip()
        if f.getlength(longer) > widest and lines[-1]:
            lines.append(word)
        else:
            lines[-1] = longer
    pad, step = round(size * 0.75), round(size * 1.35)
    w = round(max(f.getlength(l) for l in lines)) + 2 * pad
    h = step * len(lines) + round(size * 0.7)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = min(h // 2, 20)
    d.rounded_rectangle((0, 0, w - 1, h - 1), r, (*fill, 240),
                        outline=(*border, 235) if border else None, width=2 if border else 0)
    ink = (28, 27, 26) if sum(fill) > 420 else (250, 249, 245)
    for i, line in enumerate(lines):
        d.text((w // 2, round(size * 0.35) + i * step + step // 2), line, font=f, fill=ink, anchor="mm")
    return img


def field_glow(rect, color="cyan"):
    """Soft glowing frame around a focused input field."""
    from PIL import Image, ImageDraw, ImageFilter
    l, t, r, b = rect
    pad = 10
    w, h = max(1, (r - l) + 2 * pad), max(1, (b - t) + 2 * pad)
    rgb = shade(color)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle((pad - 2, pad - 2, w - pad + 1, h - pad + 1), 10, outline=(*rgb, 230), width=3)
    glow = img.filter(ImageFilter.GaussianBlur(4))
    return Image.alpha_composite(glow, img), l - pad, t - pad


def picture(area, items):
    """All drawings on one transparent image the size of the monitor."""
    from PIL import Image, ImageDraw
    left, top, w, h = area
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for it in items:
        color = shade(it.get("color", "orange"))
        x, y = round(it.get("x", 0) - left), round(it.get("y", 0) - top)
        x2, y2 = round(it.get("to_x", x + left) - left), round(it.get("to_y", y + top) - top)  # physical to picture
        kind = it.get("kind", "label")
        if kind in ("ring", "box"):
            if abs(x2 - x) < 8 or abs(y2 - y) < 8:  # no size given
                x, y, x2, y2 = x - 38, y - 38, x + 38, y + 38
            box = (min(x, x2), min(y, y2), max(x, x2), max(y, y2))
            if kind == "ring":
                d.ellipse(box, outline=(*color, 255), width=6)
            else:
                d.rounded_rectangle(box, 10, outline=(*color, 255), width=5)
        elif kind == "arrow":
            d.line((x, y, x2, y2), fill=(*color, 255), width=7)
            a = math.atan2(y2 - y, x2 - x)
            d.polygon([(x2 + 8 * math.cos(a), y2 + 8 * math.sin(a))] +
                      [(x2 - 24 * math.cos(a + s), y2 - 24 * math.sin(a + s)) for s in (0.45, -0.45)], fill=(*color, 255))
    for it in items:  # words last, so that nothing covers them
        if it.get("text"):
            words = pill(str(it["text"])[:600], max(12, min(72, int(it.get("size", 19)))),
                         shade(it.get("color", "black")) if it.get("kind", "label") == "label" else (28, 27, 26),
                         min(w - 80, 900), True)
            x = round(it.get("to_x", it.get("x", 0)) - left if it.get("kind") == "box" else it.get("x", 0) - left)
            y = round(it.get("y", 0) - top) - (words.height // 2 + 48 if it.get("kind") in ("ring", "box") else 0)
            img.alpha_composite(words, (max(0, min(w - words.width, x - words.width // 2)),
                                        max(0, min(h - words.height, y - words.height // 2))))
    return img


def _run():
    from PIL import Image, ImageDraw, ImageFilter
    system.start_process()
    halo_img = Image.new("RGBA", (72, 72), (0, 0, 0, 0))
    ImageDraw.Draw(halo_img).ellipse((18, 18, 54, 54), outline=(217, 119, 87, 255), width=5)
    halo_img = Image.alpha_composite(halo_img.filter(ImageFilter.GaussianBlur(6)), halo_img)
    orb, caption, halo, canvas, field = (system.Layer() for _ in range(5))
    frames, seen, kind = {}, {}, "done"
    started = float(os.environ.get("TALKDIVE_OVERLAY_STARTED") or _started or time.time())
    for path in (STATUS, DRAW, FOCUS):
        mtime = os.path.getmtime(path) if os.path.exists(path) else 0
        seen[path] = mtime if mtime < started else 0
    hide = until = focus_until = esc = n = 0
    was_down = False

    def news(path):
        try:
            stamp = os.path.getmtime(path)
            if stamp == seen[path]:
                return None
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            return None
        if text:
            seen[path] = stamp
        return text

    while True:
        now = time.time()
        system.pump()
        middle = system.main_size()[0] // 2
        top = system.top_inset() if hasattr(system, "top_inset") else system.TOP
        status = news(STATUS)
        if status:
            head, _, text = status.partition("\n")
            if head in STAYS:
                kind, hide = head, now + STAYS[head] if text else 0
                if text:
                    fill, border = CARD_STYLE.get(head, ((28, 27, 26), None))
                    img = pill(text if len(text) < 240 else "... " + text[-235:], fill=fill, border=border)
                    caption.paint(img, middle - img.width // 2, top + ORB - 4)
        drawing = news(DRAW)
        if drawing:
            try:
                d = json.loads(drawing)
                until = d["until"] if d["items"] else 0
                if until > now:
                    canvas.paint(picture(d["area"], d["items"]), d["area"][0], d["area"][1])
            except Exception:  # a bad drawing must not take the orb down with it
                until = 0
        focus_msg = news(FOCUS)
        if focus_msg:
            try:
                f = json.loads(focus_msg)
                focus_until = f["until"] if f.get("rect") else 0
                if focus_until > now:
                    fimg, fx, fy = field_glow(f["rect"], f.get("color", "cyan"))
                    field.paint(fimg, fx, fy)
            except Exception:
                focus_until = 0
        if now > until:
            canvas.hide()
        if now > focus_until:
            field.hide()
        live = now < hide or session
        if live:
            if now >= hide:  # nothing to say, but still on
                kind = "listening"
                caption.hide()
            if kind not in frames:
                frames[kind] = orb_frames(COLORS[kind])
            n += 1
            orb.paint(frames[kind][n % FRAMES], middle - ORB // 2, top)
            if kind == "working":
                x, y = system.cursor()
                if halo.visible:
                    halo.move(x - 36, y - 36)
                else:
                    halo.paint(halo_img, x - 36, y - 36)
            else:
                halo.hide()
            down = system.esc_down()
            if down and not was_down:
                if now - esc < 1:
                    open(STOP, "w").close()
                    ended.set()
                    if __name__ == "__main__":
                        print("ended", flush=True)
                    show("done", "Stopped")
                esc = now
            was_down = down
        else:
            for layer in (orb, caption, halo):
                layer.hide()
        time.sleep(1 / FPS if live else 0.12)


_child = None
_started = 0.0


def start():
    """On a Mac only the main thread of a program may show windows, so there this runs as a program of its own."""
    global _child, _started
    _started = time.time()
    if sys.platform != "darwin":
        threading.Thread(target=_run, daemon=True).start()
        return
    env = {**os.environ, "TALKDIVE_OVERLAY_STARTED": str(_started)}
    _child = subprocess.Popen([sys.executable, os.path.abspath(__file__)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, env=env)

    def listen():
        for line in _child.stdout:
            if line.strip() == "ended":
                ended.set()
    threading.Thread(target=listen, daemon=True).start()


def set_session(on):
    """While a session is on, the orb stays up."""
    global session
    session = on
    if _child and _child.poll() is None:
        _child.stdin.write("on\n" if on else "off\n")
        _child.stdin.flush()


def _follow():
    """In the separate program: what set_session() says. Ends together with Jarvis."""
    global session
    for line in sys.stdin:
        session = line.strip() == "on"
    os._exit(0)


if __name__ == "__main__":
    threading.Thread(target=_follow, daemon=True).start()
    _run()
