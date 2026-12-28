"""Buttons that send, delete or cost money are recognised under the mouse, on any monitor. Real text recognition, drawn screen."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image, ImageDraw, ImageFont
import pc, system, tools
system.start_process()
font = ImageFont.truetype(system.FONT, 20)
screen = Image.new("RGB", (3840, 1080), "#f4f4f6")
d = ImageDraw.Draw(screen)
BUTTONS = {"Send": (300, 300), "Settings": (300, 420), "Delete account": (900, 300), "Order now": (900, 420), "Apply": (1500, 300),
           "Post": (2500, 500), "Orders": (3780, 1060), "Pay": (1890, 14)}
for word, (x, y) in BUTTONS.items():
    w = d.textlength(word, font) / 2
    d.rounded_rectangle((x - w - 12, y - 18, x + w + 12, y + 18), 8, fill="#36c")
    d.text((x - w, y - 13), word, font=font, fill="white")
d.text((300, 600), "I will send the letter about the delivery to you on Friday morning", font=font, fill="black")
pc.monitors = lambda: [(-1920, 0, 0, 1080), (0, 0, 1920, 1080)]
pc.grab = lambda b: screen.crop((b[0] + 1920, b[1], b[2] + 1920, b[3]))
pc.state = lambda: {"shot": {"left": -1920, "top": 0, "scale": 1, "size": [1920, 1080]}}


def refused(step):
    try:
        tools.check_asked(step)
    except ValueError:
        return True
    return False


for word, (x, y) in BUTTONS.items():
    began = time.time()
    got = refused({"do": "click", "x": x + 8, "y": y + 5})
    print(f"{word}: {'asks first' if got else 'goes ahead'}, {(time.time() - began) * 1000:.0f} ms, read {tools.under(x + 8 - 1920, y + 5)!r}")
    assert got == (word in ("Send", "Delete account", "Order now", "Post", "Pay")), word
assert not refused({"do": "click", "x": 420, "y": 610}), "a sentence is no button"
assert refused({"do": "click_text", "text": "Send"}) and not refused({"do": "click_text", "text": "Friends"})
print("ask ok")
