"""What Jarvis shows on screen: a glowing orb with a caption, a glow around the mouse, and drawings.

Nothing here takes focus, clicks pass through, and none of it appears in screenshots (so Claude sees the
real screen). Any process can call show() and draw(): they write small files that the listener's thread
picks up. While the orb is up, Esc twice within a second ends the Jarvis session. The orb stays up for as long
as the session lasts, so that nobody is muted without seeing it.
"""
import ctypes, json, math, os, threading, time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS = os.path.join(HERE, "status.txt")
DRAW = os.path.join(HERE, "draw.json")
STOP = os.path.join(HERE, "STOP")
STAYS = {"listening": 200, "working": 25, "done": 4}  # seconds without news before the orb hides
COLORS = {"listening": ((255, 120, 90), (255, 190, 120)), "working": ((217, 119, 87), (250, 160, 200)),
          "done": ((90, 190, 120), (170, 235, 170))}
NAMED = {"orange": "#d97757", "red": "#e5484d", "green": "#30a46c", "blue": "#3e8ff0", "yellow": "#ffd43b",
         "white": "#ffffff", "black": "#1c1b1a", "purple": "#8e6fd8"}
ORB, FRAMES, FPS = 84, 36, 24
session = False             # a Jarvis session is on (set by Jarvis.py in this same process)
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


def point(x, y, label):
    user32 = ctypes.windll.user32
    draw([0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)],
         [{"kind": "ring", "x": x, "y": y}, {"kind": "label", "x": x, "y": y + 62, "text": label}], 6)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("w", wintypes.LONG), ("h", wintypes.LONG), ("planes", wintypes.WORD),
                ("bits", wintypes.WORD), ("comp", wintypes.DWORD), ("image", wintypes.DWORD), ("xp", wintypes.LONG),
                ("yp", wintypes.LONG), ("used", wintypes.DWORD), ("important", wintypes.DWORD)]


class BLEND(ctypes.Structure):
    _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_byte)]


class Layer:
    """A borderless window with real transparency."""

    def __init__(self):
        self.u, self.g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        self.u.CreateWindowExW.restype = wintypes.HWND
        self.u.GetDC.restype = self.g.CreateCompatibleDC.restype = wintypes.HDC
        self.g.CreateDIBSection.restype = wintypes.HBITMAP
        self.g.SelectObject.restype = wintypes.HGDIOBJ
        # layered, click-through, no taskbar button, never activated, on top
        self.hwnd = wintypes.HWND(self.u.CreateWindowExW(0x80000 | 0x20 | 0x80 | 0x08000000 | 8, "Static", None,
                                                         0x80000000, 0, 0, 1, 1, None, None, None, None))
        if not os.environ.get("JARVIS_SHOW_IN_SCREENSHOTS"):
            self.u.SetWindowDisplayAffinity(self.hwnd, 0x11)
        self.visible = False

    def paint(self, img, x, y):
        import numpy as np
        a = np.asarray(img, "u2")
        px = np.empty_like(a)
        for to, frm in ((0, 2), (1, 1), (2, 0)):
            px[..., to] = a[..., frm] * a[..., 3] // 255
        px[..., 3] = a[..., 3]
        data = px.astype("u1").tobytes()
        h, w = a.shape[:2]
        screen = wintypes.HDC(self.u.GetDC(None))
        dc = wintypes.HDC(self.g.CreateCompatibleDC(screen))
        bits, head = ctypes.c_void_p(), BITMAPINFOHEADER(40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bmp = wintypes.HBITMAP(self.g.CreateDIBSection(dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0))
        ctypes.memmove(bits, data, len(data))
        old = wintypes.HGDIOBJ(self.g.SelectObject(dc, bmp))
        self.u.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(wintypes.POINT(x, y)),
                                   ctypes.byref(wintypes.SIZE(w, h)), dc, ctypes.byref(wintypes.POINT(0, 0)), 0,
                                   ctypes.byref(BLEND(0, 0, 255, 1)), 2)
        self.g.SelectObject(dc, old)
        self.g.DeleteObject(bmp)
        self.g.DeleteDC(dc)
        self.u.ReleaseDC(None, screen)
        if not self.visible:
            self.u.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x53)  # show on top, not activated
            self.visible = True

    def move(self, x, y):
        self.u.SetWindowPos(self.hwnd, wintypes.HWND(-1), x, y, 0, 0, 0x11)

    def hide(self):
        if self.visible:
            self.u.ShowWindow(self.hwnd, 0)
            self.visible = False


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
    return ImageFont.truetype("segoeuib.ttf" if bold else "segoeui.ttf", size)


def shade(color):
    from PIL import ImageColor
    try:
        return ImageColor.getrgb(NAMED.get(str(color).lower(), color))[:3]
    except (ValueError, AttributeError):
        return ImageColor.getrgb(NAMED["orange"])


def pill(text, size=17, fill=(28, 27, 26), widest=620, bold=False):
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
    d.rounded_rectangle((0, 0, w - 1, h - 1), min(h // 2, 20), (*fill, 238))
    ink = (28, 27, 26) if sum(fill) > 420 else (250, 249, 245)
    for i, line in enumerate(lines):
        d.text((w // 2, round(size * 0.35) + i * step + step // 2), line, font=f, fill=ink, anchor="mm")
    return img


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
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    user32 = ctypes.WinDLL("user32")
    halo_img = Image.new("RGBA", (72, 72), (0, 0, 0, 0))
    ImageDraw.Draw(halo_img).ellipse((18, 18, 54, 54), outline=(217, 119, 87, 255), width=5)
    halo_img = Image.alpha_composite(halo_img.filter(ImageFilter.GaussianBlur(6)), halo_img)
    orb, caption, halo, canvas = Layer(), Layer(), Layer(), Layer()
    frames, seen, kind = {}, {}, "done"
    for path in (STATUS, DRAW):
        seen[path] = os.path.getmtime(path) if os.path.exists(path) else 0
    hide = until = esc = n = 0
    was_down = False
    msg, spot = wintypes.MSG(), wintypes.POINT()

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
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            user32.DispatchMessageW(ctypes.byref(msg))
        middle = user32.GetSystemMetrics(0) // 2
        status = news(STATUS)
        if status:
            head, _, text = status.partition("\n")
            if head in STAYS:
                kind, hide = head, now + STAYS[head] if text else 0
                if text:
                    img = pill(text if len(text) < 240 else "... " + text[-235:])
                    caption.paint(img, middle - img.width // 2, 8 + ORB - 6)
        drawing = news(DRAW)
        if drawing:
            try:
                d = json.loads(drawing)
                until = d["until"] if d["items"] else 0
                if until > now:
                    canvas.paint(picture(d["area"], d["items"]), d["area"][0], d["area"][1])
            except Exception:  # a bad drawing must not take the orb down with it
                until = 0
        if now > until:
            canvas.hide()
        live = now < hide or session
        if live:
            if now >= hide:  # nothing to say, but still on
                kind = "listening"
                caption.hide()
            if kind not in frames:
                frames[kind] = orb_frames(COLORS[kind])
            n += 1
            orb.paint(frames[kind][n % FRAMES], middle - ORB // 2, 6)
            if kind == "working":
                user32.GetCursorPos(ctypes.byref(spot))
                if halo.visible:
                    halo.move(spot.x - 36, spot.y - 36)
                else:
                    halo.paint(halo_img, spot.x - 36, spot.y - 36)
            else:
                halo.hide()
            down = user32.GetAsyncKeyState(0x1B) & 0x8000
            if down and not was_down:
                if now - esc < 1:
                    open(STOP, "w").close()
                    ended.set()
                    show("done", "Stopped")
                esc = now
            was_down = down
        else:
            for layer in (orb, caption, halo):
                layer.hide()
        time.sleep(1 / FPS if live else 0.12)


def start():
    threading.Thread(target=_run, daemon=True).start()
