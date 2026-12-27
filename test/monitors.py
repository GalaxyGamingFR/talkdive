"""Every monitor can be looked at, and two processes can use the state file without wiping each other. No input is sent."""
import os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ctypes, tempfile
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import overlay, pc, tools
overlay.show = lambda *a: None
pc.STATE = os.path.join(tempfile.gettempdir(), "jarvis-test-state.json")
if len(sys.argv) > 1:
    for n in range(400):
        pc.save(**{sys.argv[1]: n})
        assert pc.state().get(sys.argv[1]) == n
    sys.exit()
if os.path.exists(pc.STATE):
    os.remove(pc.STATE)
jobs = [subprocess.Popen([sys.executable, __file__, k]) for k in ("shot", "aim", "ours")]
assert [j.wait() for j in jobs] == [0, 0, 0] and pc.state() == dict.fromkeys(("shot", "aim", "ours"), 399), pc.state()
print("state file ok")
os.remove(pc.STATE)
out, bad = tools.watch_live(0.5)  # used to fail with KeyError 'shot'
print("watch_live without a screenshot:", out[0]["text"][:60], "error" if bad else "ok")
assert not bad
mons = pc.monitors()
print("monitors:", mons)
for n, m in enumerate(mons, 1):
    out, bad = tools.computer([{"do": "monitor", "amount": n}])
    shot = pc.state()["shot"]
    print(n, out[0]["text"].split("Screenshot")[1], "looks at", (shot["left"], shot["top"]), shot["size"])
    assert not bad and (shot["left"], shot["top"]) == m[:2]
out, bad = tools.computer([{"do": "monitor", "amount": 9}])
assert bad and "monitors" in out[0]["text"]
os.remove(pc.STATE)
print("monitors ok")
