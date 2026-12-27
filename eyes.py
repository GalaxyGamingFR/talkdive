"""Local eyes: read the text on the screen with Windows' own OCR, many times a second and without asking Claude."""
import asyncio, difflib, re
import numpy as np

_engine = None


def _ocr(img):
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
    global _engine
    _engine = _engine or OcrEngine.try_create_from_user_profile_languages()
    if _engine is None:
        raise ValueError("Windows has no text recognition installed for this language")
    writer = DataWriter()
    writer.write_bytes(img.convert("RGBA").tobytes("raw", "BGRA"))
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, img.width, img.height)

    async def go():
        return await _engine.recognize_async(bitmap)
    return asyncio.run(go())


def words(img):
    """[[(word, left, top, right, bottom), ...] per line], in pixels of img."""
    lines = []
    for line in _ocr(img).lines:
        row = []
        for w in line.words:
            r = w.bounding_rect
            row.append((w.text, r.x, r.y, r.x + r.width, r.y + r.height))
        lines.append(row)
    return lines


def plain(text):
    return re.sub(r"[^a-z0-9$%.@ ]+", "", text.lower()).strip()


def find(lines, wanted):
    """Boxes where the text appears, the best kind of match only: whole line, then whole words, then nearly."""
    want = plain(wanted).split()
    whole, part, near = [], [], []
    if not want:
        return []
    for row in lines:
        have = [plain(w[0]) for w in row]
        for i in range(len(row) - len(want) + 1):
            chunk = row[i:i + len(want)]
            box = (chunk[0][1], min(w[2] for w in chunk), chunk[-1][3], max(w[4] for w in chunk))
            text = have[i:i + len(want)]
            if text == want:
                (whole if len(row) == len(want) else part).append(box)
            elif len("".join(want)) > 3 and difflib.SequenceMatcher(None, " ".join(text), " ".join(want)).ratio() > 0.82:
                near.append(box)
    return whole or part or near


def is_blank(img):
    return float(np.asarray(img.reduce(8).convert("L")).std()) < 2
