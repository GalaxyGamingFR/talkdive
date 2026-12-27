"""A pretend screen, so that video tests never show anything on the real one. As a program: tools.py on that screen.

A ball goes right for 3 s and back for 3 s. A green square flashes for 0.25 s at the times in FLASHES.
"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image, ImageDraw
import overlay, pc, reel, tools

BEGAN = float(os.environ.setdefault("FAKE_BEGAN", str(time.time())))
FLASHES = json.loads(os.environ.get("FAKE_FLASHES", "[3.0, 7.5]"))
AREA = (0, 0, 1920, 1080)


def frame(*args, **kwargs):
    t = time.time() - BEGAN
    img = Image.new("RGB", AREA[2:], (30, 30, 40))
    d = ImageDraw.Draw(img)
    x = 160 + 1600 * (1 - abs((t % 6) / 3 - 1))
    d.ellipse((x - 90, 480, x + 90, 660), fill=(230, 60, 60))
    if any(f <= t < f + 0.25 for f in FLASHES):
        d.rectangle((830, 80, 1090, 320), fill=(60, 230, 90))
    return img


class Grab:
    grab = staticmethod(frame)


reel.ImageGrab = Grab
shot = {"left": 0, "top": 0, "scale": 4 / 3, "size": [1920, 1080]}
pc.state = lambda: {"shot": shot}
pc.save = lambda **k: None
pc.front = lambda: (1, 1)
pc.settle = lambda *a: None
pc.capture = lambda *a: (frame().resize((1440, 810)), "Ball video")
pc.screen = lambda: (frame(), 0, 0)
pc.check_allowed = lambda: (_ for _ in ()).throw(ValueError("no input in tests"))
overlay.show = overlay.draw = lambda *a: None

if __name__ == "__main__":
    tools.main()
