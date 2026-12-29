"""Live screen recording into memory: turns any stretch into a timed filmstrip (Claude) or native MP4 / frames (Gemini).

Nothing is written to disk. Claude receives a 480 px tiled JPEG filmstrip; Gemini receives an in-memory MP4
clip (via ffmpeg when installed) or chronological 480 px JPEG frames.
"""
import base64, collections, io, shutil, subprocess, threading, time
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import pc, system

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
                img = pc.grab(self.area or pc.area())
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
    d, font = ImageDraw.Draw(sheet), ImageFont.truetype(system.BOLD, 20)
    for i, (t, img, _) in enumerate(frames):
        x, y = i % columns * w, i // columns * h
        sheet.paste(img.resize((w, h)), (x, y))
        label = f"{t - zero:+.1f}s" if t < zero else f"{t - zero:.1f}s"
        d.rectangle((x, y, x + 12 + d.textlength(label, font), y + 27), fill="black")
        d.text((x + 6, y), label, fill="white", font=font)
        d.rectangle((x, y, x + w - 1, y + h - 1), outline="black")
    return sheet


def _stamp(img, label):
    """Return a copy of img with a crisp timestamp badge in the top-left corner."""
    out = img.copy()
    d, font = ImageDraw.Draw(out), ImageFont.truetype(system.BOLD, 18)
    d.rectangle((0, 0, 12 + d.textlength(label, font), 25), fill="black")
    d.text((6, 0), label, fill="white", font=font)
    return out


def frame_jpegs(frames, zero, most=10):
    """Individual timestamped JPEG frames as base64 strings (sharper than a tiled filmstrip for multi-image models)."""
    chosen = pick(frames, most=most)
    out = []
    for t, img, _ in chosen:
        label = f"{t - zero:+.1f}s" if t < zero else f"{t - zero:.1f}s"
        buf = io.BytesIO()
        _stamp(img, label).save(buf, "JPEG", quality=80)
        out.append(base64.b64encode(buf.getvalue()).decode("ascii"))
    return out


def mp4_bytes(frames, zero, fps=4, most=24):
    """Encode recent frames into an in-memory MP4 clip via ffmpeg (if installed), else None. Nothing hits disk."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or len(frames) < 2:
        return None
    chosen = pick(frames, most=most)
    w, h = chosen[0][1].size
    w, h = w - (w % 2), h - (h % 2)  # H.264 requires even dimensions
    if w < 16 or h < 16:
        return None
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p",
        "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1",
    ]
    raw = bytearray()
    for t, img, _ in chosen:
        label = f"{t - zero:+.1f}s" if t < zero else f"{t - zero:.1f}s"
        im = _stamp(img, label)
        if im.size != (w, h):
            im = im.resize((w, h))
        raw.extend(im.convert("RGB").tobytes())
    try:
        r = subprocess.run(cmd, input=bytes(raw), capture_output=True, timeout=10,
                           creationflags=getattr(system, "NO_WINDOW", 0))
        return r.stdout if r.returncode == 0 and len(r.stdout) > 200 else None
    except (OSError, subprocess.SubprocessError):
        return None


def video_parts(frames, zero, heading, native_video=False):
    """Return message content parts: native MP4 / multi-frame for Gemini, or a tiled filmstrip for Claude."""
    if not frames:
        return []
    if native_video:
        clip = mp4_bytes(frames, zero)
        if clip:
            return [
                {"type": "text", "text": heading + " (native MP4 video; don't aim clicks with this):"},
                {"type": "video", "source": {"type": "base64", "media_type": "video/mp4",
                                             "data": base64.b64encode(clip).decode("ascii")}},
            ]
        jpegs = frame_jpegs(frames, zero, most=10)
        return ([{"type": "text", "text": heading + " (chronological frames; don't aim clicks with this):"}] +
                [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b}} for b in jpegs])
    return [
        {"type": "text", "text": heading + ", in reading order (don't aim clicks with this):"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": pc.jpeg(strip(frames, zero))}},
    ]
