"""Runs the spoken clips in this folder through the real wake detection and request recording."""
import glob, os, sys, wave
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import HeyClaude as H, Jarvis as J, overlay
H.log = lambda t: None
overlay.show = lambda *a: None
asr, ears = H.Detector.load(), J.Ears(H.Detector.load)
rng = np.random.default_rng(1)

for f in sorted(glob.glob(os.path.join(HERE, "*.wav"))):
    with wave.open(f) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("f4") / 32768 * 0.3
    x = np.r_[np.zeros(H.RATE), x, np.zeros(8 * H.RATE)]
    x = (x + rng.normal(0, 0.0008, len(x))).astype("f4")
    det, said, rec, words = H.Detector(asr), None, None, None
    for i in range(0, len(x) - H.HOP, H.HOP):
        if rec:
            for k in range(i, i + H.HOP, H.BLOCK):
                words = rec.feed(x[k:k + H.BLOCK])
                if words is not None:
                    break
            if words is not None:
                break
        else:
            said = det.feed(x[i:i + H.HOP], False)
            if said == "jarvis":
                rec = J.Recording(ears, det.audio, min(det.levels))
            elif said:
                break
    print(f"{os.path.basename(f):14} {said} -> {words!r}")
