"""Local eyes: read the text on the screen with the system's own OCR, many times a second and without asking Claude."""
import difflib, re
import numpy as np
from system import words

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


def exact(lines, wanted):
    """Boxes of the lines that say exactly this and nothing else, as a button does."""
    want = plain(wanted)
    return [(row[0][1], min(w[2] for w in row), row[-1][3], max(w[4] for w in row))
            for row in lines if want and plain(" ".join(w[0] for w in row)) == want]


def is_blank(img):
    return float(np.asarray(img.reduce(8).convert("L")).std()) < 2
