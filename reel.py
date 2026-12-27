"""Live video for Claude: records the screen into memory and turns any stretch of it into one timed filmstrip.

Claude takes no video, but reads a grid of frames with times on it in about a second (faster and more
exact than sending real video to Gemini). Nothing is written to disk.
"""
import collections, threading, time
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageGrab
import pc

COLUMNS, TILE = 4, 480
MOVED = 0.004  # share of the screen that has to differ to count as movement


class Reel:
    """Keeps the last `seconds` of the monitor in use. Ends by itself 30 s after the last touch()."""

    def __init__(self, seconds=20, rate=8, area=None):
        self.frames = collections.deque(maxlen=int(seconds * rate))  # (time, picture, tiny grey copy)
        self.rate, self.area, self.on = rate, area, True
        self.touch()
        threading.Thread(target=self._run, daemon=True).start()

    def touch(self):
        self.touched = time.time()

    def stop(self):
        self.on = False

    def _run(self):
        while self.on and time.time() - self.touched < 30:
            t = time.time()
            try:
                img = ImageGrab.grab(self.area, all_screens=True) if self.area else pc.screen()[0]
                img = img.reduce(max(1, img.width // TILE)).resize((TILE, round(TILE * img.height / img.width)))
                self.frames.append((t, img, np.asarray(img.reduce(2).convert("L"), "i2")))
            except OSError:  # locked screen
                time.sleep(0.5)
            time.sleep(max(0.01, 1 / self.rate - (time.time() - t)))
        self.on = False

    def since(self, t):
        return [f for f in list(self.frames) if f[0] > t]


def moves(frames):
    """How many of the frames differ from the one before."""
    return sum(pc.changed(a[2], b[2]) > MOVED for a, b in zip(frames, frames[1:]))


def pick(frames, most=16):
    """Spread evenly over time, but within each slot take what differs most, so that short events are not lost."""
    if len(frames) <= most:
        return frames
    start, step = frames[0][0], (frames[-1][0] - frames[0][0] + 0.001) / most
    slots = [[] for _ in range(most)]
    for f in frames:
        slots[int((f[0] - start) / step)].append(f)
    out = []
    for slot in filter(None, slots):
        out.append(max(slot, key=lambda f: float(abs(f[2] - out[-1][2]).mean())) if out else slot[0])
    return out


def strip(frames, zero):
    """One picture with the frames in reading order; each shows its time in seconds counted from `zero`."""
    frames = pick(frames)
    w, h = frames[0][1].size
    columns = min(COLUMNS, len(frames))
    sheet = Image.new("RGB", (columns * w, -(-len(frames) // columns) * h))
    d, font = ImageDraw.Draw(sheet), ImageFont.truetype("segoeuib.ttf", 20)
    for i, (t, img, _) in enumerate(frames):
        x, y = i % columns * w, i // columns * h
        sheet.paste(img.resize((w, h)), (x, y))
        label = f"{t - zero:+.1f}s" if t < zero else f"{t - zero:.1f}s"
        d.rectangle((x, y, x + 12 + d.textlength(label, font), y + 27), fill="black")
        d.text((x + 6, y), label, fill="white", font=font)
        d.rectangle((x, y, x + w - 1, y + h - 1), outline="black")
    return sheet
