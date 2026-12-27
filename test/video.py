"""Live video on a pretend screen (nothing is shown or clicked on the real one).

  video.py          checks that watch and watch_live catch short flashes, without Claude
  video.py claude   a real Jarvis session follows the video live; prints how fast it reacts
"""
import base64, io, json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(here), here]
sys.stdout.reconfigure(encoding="utf-8")
CLAUDE = "claude" in sys.argv
WARM = 5
flashes = [7.0, 13.0, 18.5] if CLAUDE else [2.0, 7.5]
os.environ.update(FAKE_BEGAN=str(time.time() + (WARM if CLAUDE else 0)), FAKE_FLASHES=json.dumps(flashes))
import fake_screen, pc, tools
stamp = lambda: f"{time.time() - fake_screen.BEGAN:5.1f}s"

if not CLAUDE:
    import numpy as np
    from PIL import Image

    def green(content):
        data = base64.b64decode(next(c for c in content if c["type"] == "image")["data"])
        a = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), int)
        return bool(((abs(a[..., 0] - 60) < 45) & (a[..., 1] > 180) & (abs(a[..., 2] - 90) < 45)).sum() > 500)

    t = time.time()
    out, _ = tools.computer([{"do": "watch", "amount": 4}])
    print(f"watch 4 s: took {time.time() - t:.1f} s, flash caught: {green(out)}")
    hits = []
    for _ in range(3):
        t = time.time()
        out, _ = tools.watch_live(2)
        hits.append(green(out))
        print(f"watch_live 2 s: took {time.time() - t:.1f} s, {out[0]['text'][:32]}")
        time.sleep(1.2)  # Claude thinks; the second flash falls in one of these gaps or right next to it
    print("second flash caught:", any(hits), hits)
    sys.exit()

import Jarvis
pc.say = lambda text: print(stamp(), "SAYS", text)
Jarvis.TOOLS = os.path.join(here, "fake_screen.py")
real = json.loads


def spy(line, *a, **k):
    m = real(line, *a, **k)
    if isinstance(m, dict) and m.get("type") == "user":
        for p in m["message"]["content"]:
            if isinstance(p, dict) and p.get("is_error"):
                print(stamp(), "TOOL ERROR", str(p["content"])[:300])
    return m


Jarvis.json.loads = spy
brain = Jarvis.Brain(lambda t: print(stamp(), t))
brain.warm()
time.sleep(WARM)
brain.ask("Watch this live, and say flash every time a green square flashes. Stop after the third one.")
for _ in range(280):
    if not brain.busy:
        break
    time.sleep(0.1)
brain.proc.kill()
print("flashes were at", flashes)
