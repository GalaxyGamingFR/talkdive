"""watch and settle against the real screen (looks only)."""
import ctypes, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import overlay, pc, tools
overlay.start()
time.sleep(1.2)
t = time.time(); pc.settle(); print(f"settle {time.time() - t:.2f} s")
overlay.point(500, 400, "one")
real, n = pc.glance, [0]
def moving(area=None):  # pretend a quarter of the screen changes every time
    g = real().copy(); n[0] += 1; g[: len(g) // 4] = 200 * (n[0] % 2); return g
pc.glance = moving
t = time.time(); tools.reel.MOVED = 0; out, err = tools.computer([{"do": "watch", "amount": 2}])
print(f"watch 2 s took {time.time() - t:.2f} s, error={err}:", [c.get("text", "image")[:40] for c in out])
overlay.show("done", "")  # the real bar shows this too, so clear it
