"""Sends typed requests to a real Jarvis session and prints every step with timings. Does not speak.

  live.py "request" ["follow-up sent 3 s later, while it works"]
"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import Jarvis, overlay, pc
sys.stdout.reconfigure(encoding="utf-8")
start = time.time()
stamp = lambda: f"{time.time() - start:6.1f}s "
pc.say = lambda text: print(stamp() + "SAYS " + text)
if os.environ.get("JARVIS_MODEL"):
    Jarvis.MODEL = os.environ["JARVIS_MODEL"]
brain = Jarvis.Brain(lambda t: print(stamp() + t))
show = overlay.show
overlay.show = lambda kind, text: (print(stamp() + f"[{kind}] {text[:150]}"), show(kind, text))
if os.path.exists(pc.STOP):
    os.remove(pc.STOP)
brain.warm()
time.sleep(4)  # in real use it warms up while you are still talking
start = time.time()
real = json.loads
def spy(line, *a, **k):
    m = real(line, *a, **k)
    if isinstance(m, dict) and m.get("type") == "assistant":
        for p in m["message"]["content"]:
            if p["type"] == "tool_use":
                print(stamp() + "TOOL " + p["name"] + " " + json.dumps(p["input"])[:300])
    if isinstance(m, dict) and m.get("type") == "system" and m.get("subtype") == "init":
        print(stamp() + "tools: " + ", ".join(m["tools"]))
    return m
Jarvis.json.loads = spy
brain.ask(sys.argv[1])
for follow_up in sys.argv[2:]:
    end = time.time() + 3
    brain.proc and [time.sleep(0.1) for _ in range(30)]
    brain.ask(follow_up)
deadline = time.time() + 100
idle = 0
for _ in range(1000):
    idle = 0 if brain.busy else idle + 1
    if idle > 15 or time.time() > deadline:
        break
    time.sleep(0.1)
brain.proc.kill()
