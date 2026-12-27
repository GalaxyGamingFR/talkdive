"""Starting on a request before it is certain that the user had finished. Real Claude, typed, silent. Draws one label.

Nothing may be said or done before confirm(), and nothing of a guess that was taken back may ever come out.
"""
import json, os, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import Jarvis, overlay, pc
sys.stdout.reconfigure(encoding="utf-8")
overlay.show = lambda *a: None
if os.path.exists(pc.STOP):
    os.remove(pc.STOP)
said, answer = [], threading.Event()
brain = Jarvis.Brain(lambda t: print("   log:", t))


def say(text):
    said.append(text)
    print("   SAYS", text)
    answer.set()


def expect(*words):
    assert answer.wait(25), "no answer"
    answer.clear()
    assert any(w in said[-1].lower() for w in words), said
    assert len(said) == 1, said
    said.clear()


real = json.loads


def loads(line, *a, **k):
    m = real(line, *a, **k)
    for part in m["message"]["content"] if isinstance(m, dict) and m.get("type") == "assistant" else []:
        if part["type"] == "tool_use":
            print("   TOOL", part["name"], json.dumps(part["input"])[:200])
    return m


json.loads = loads
brain.say = say
brain.warm()
answer.wait(8)

print("1. the answer waits for confirm")
brain.guess("What is the capital of Peru?")
time.sleep(4)
assert not said and brain.held, "it should be ready but silent"
t = time.time()
brain.confirm()
expect("lima")
print(f"   ok, {time.time() - t:.2f} s after confirm")

print("2. confirmed while Claude still thinks")
brain.quiet_since = time.time() - 0.5
brain.guess("What is the capital of Japan?")
time.sleep(0.5)
brain.confirm()
expect("tokyo")

print("3. taken back at once, then the whole request")
brain.guess("What is the capital of France?")
time.sleep(0.4)
brain.drop()
time.sleep(0.5)
brain.guess("What is the capital of France's southern neighbour Spain?")
time.sleep(0.5)
brain.confirm()
expect("madrid")

print("4. taken back after the answer was ready")
brain.guess("What is the capital of Italy?")
time.sleep(4)
brain.drop()
brain.ask("What is the capital of Italy's neighbour Austria?")
expect("vienna")

shown = os.path.join(pc.HERE, "draw.json")
drawn = lambda: os.path.getmtime(shown) if os.path.exists(shown) else 0
print("5. an action waits for confirm")
before = drawn()
brain.guess("Draw a small label that says test in the middle of the screen.")
time.sleep(5)
assert drawn() == before and not said, "it acted too early"
brain.confirm()
assert answer.wait(25), "no answer"
assert drawn() != before, "it never drew"
answer.clear()
said.clear()

print("6. an action that was taken back never happens")
before = drawn()
brain.guess("Draw a small label that says wrong in the middle of the screen.")
time.sleep(5)
brain.drop()
time.sleep(3)
assert drawn() == before and not said, "it acted on a guess that was taken back"
brain.ask("What is two plus two?")
expect("4", "four")
with open(shown, encoding="utf-8") as f:  # it may tidy up the label of step 5
    assert "wrong" not in f.read(), "it acted on a guess that was taken back"
print("all ok")
brain.proc.stdin.close()
