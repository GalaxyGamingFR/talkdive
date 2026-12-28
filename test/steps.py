"""Steps are carried out while Claude writes them. Pretend Claude, pretend hands: nothing on the screen is touched.

Checks that a step runs before the answer is finished, that nothing runs before confirm() or after stop, drop or a
correction, that a failed step stops the ones after it, that Claude is shown the screen when it asks, and that the
rest of a sentence waits for the first part.
"""
import json, os, queue, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image
import Jarvis, eyes, lines, orders, overlay, pc, tools

real_step, reads, did, said, state = tools.step, [""], [], [], {}
overlay.show = lambda *a: None
pc.state, pc.save = lambda: state, lambda **k: state.update(k)
pc.front = lambda: (1, 1)
pc.capture = lambda *a: (Image.new("RGB", (1440, 810)), "Pretend")
pc.settle = lambda *a: None
pc.monitors = lambda: [(0, 0, 1440, 810)]
pc.area = lambda: (0, 0, 1440, 810)
if os.path.exists(pc.STOP):
    os.remove(pc.STOP)


def step(s):
    if s.get("text") == "missing":
        raise ValueError("not there")
    if s["do"] == "wait":
        end = time.time() + s["amount"]
        while time.time() < end:
            if pc.stopped():
                raise ValueError("stopped")
            time.sleep(0.01)
    did.append(s["do"] + " " + str(s.get("text", "")))


tools.step = step
tools.under = lambda x, y: reads[0]
state["shot"] = {"left": 0, "top": 0, "scale": 1, "size": [1440, 810]}


class Pretend:
    """Answers like claude -p. say(text) writes a piece of the answer, end() finishes it."""

    def __init__(self):
        self.waiting, self.answering = [], False
        self.out, self.sent, self.stdin, self.stdout = queue.Queue(), [], self, iter(self.lines, None)

    def lines(self):
        return self.out.get()

    def write(self, text):
        m = json.loads(text)
        self.sent.append(m)
        if m["type"] == "user":
            self.waiting.append(m)
            self.next()

    def next(self):
        """Claude Code takes the next message when it is done with the one before, and says so."""
        if self.waiting and not self.answering:
            self.answering, m = True, self.waiting.pop(0)
            self.put(type="user", uuid=m["uuid"], isReplay=True, message=m["message"])

    def put(self, **m):
        self.out.put(json.dumps(m))

    def say(self, text):
        self.put(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}})

    def end(self):
        self.put(type="stream_event", event={"type": "content_block_stop"})
        self.put(type="result", subtype="success", is_error=False, result="")
        self.answering = False
        self.next()

    def asked(self):
        return [m for m in self.sent if m["type"] == "user"]

    flush, poll = lambda self: None, lambda self: None


logged = []
brain = Jarvis.Brain(logged.append)
brain.say = lambda text: said.append(text)


def fresh():
    global claude
    claude = Pretend()
    brain.proc, brain.model = claude, Jarvis.MODEL
    brain.busy, brain.turn, brain.guessed, brain.dropped = False, None, None, False
    if os.path.exists(pc.STOP):
        os.remove(pc.STOP)
    state.update(guess=None, acting=None)
    brain.question, reads[0] = 0.0, ""
    for l in (did, said, logged, orders.did):
        l.clear()
    threading.Thread(target=brain.read, args=(claude,), daemon=True).start()


def until(what, seconds=2):
    end = time.time() + seconds
    while time.time() < end:
        if what():
            return True
        time.sleep(0.005)
    return False


def settled():
    time.sleep(0.15)


fresh()
brain.ask("click the thing")
claude.say("> click 1 2\n> ty")
assert until(lambda: did == ["click "]), "the first step has to run while the second is being written"
claude.say("pe  two words\nAll ")
assert until(lambda: did == ["click ", "type  two words"]), did
claude.say("done.")
claude.end()
assert until(lambda: said == ["All done."]) and not brain.busy, said
print("runs while Claude writes: ok")

fresh()
brain.guess("click the thing")
claude.say("> click 1 2\nDone.")
claude.end()
settled()
assert not did and not said and brain.held, "nothing before confirm()"
brain.confirm()
assert until(lambda: said == ["Done."]) and did == ["click "]
print("a guess waits for confirm: ok")

fresh()
brain.guess("click the thing")
claude.say("> click 1 2\n")
settled()
brain.drop()
claude.say("> click 3 4\nDone.")
claude.end()
settled()
assert not did and not said and not brain.busy, "nothing of a guess that was taken back"
brain.ask("click another thing")
claude.say("> key a\nOther.")
claude.end()
assert until(lambda: said == ["Other."]) and did == ["key a"], (did, said)
assert "had not finished" in json.dumps(claude.asked()[-1])
print("a guess that was taken back never happens: ok")

fresh()
brain.ask("click the thing")
claude.say("> click 1 2\n> click_text missing\n> click 3 4\nDone.")
claude.end()
assert until(lambda: len(claude.asked()) == 2), "it has to hear about the step that failed"
assert did == ["click "] and not said and brain.busy and "not there" in json.dumps(claude.asked()[1])
claude.say("> key b\nNow it is done.")
claude.end()
assert until(lambda: said == ["Now it is done."]) and did == ["click ", "key b"]
print("a failed step stops the rest: ok")

fresh()
brain.ask("click the thing")
claude.say("> open x\n> look\n> click 9 9\nI made this up.")
claude.end()
assert until(lambda: len(claude.asked()) == 2) and did == ["open x"] and not said
assert any(c["type"] == "image" for c in claude.asked()[1]["message"]["content"]), "no picture"
claude.say("Seen.")
claude.end()
assert until(lambda: said == ["Seen."])
print("look: ok")

fresh()
brain.ask("click the thing")
claude.say("> wait 5\n> click 1 2\n")
settled()
began = time.time()
brain.ask("no, the other thing")
assert time.time() - began < 0.5, "a correction must not wait for the old steps"
claude.say("> click 7 7\nOld.")   # still from the answer before, had it not been interrupted
claude.end()
claude.say("> key c\nNew.")
claude.end()
assert until(lambda: said == ["New."]) and did == ["key c"], (did, said)
assert any(m.get("request", {}).get("subtype") == "interrupt" for m in claude.sent)
print("a correction: ok")

fresh()
brain.ask("click the thing")
claude.say("> wait 5\n> click 1 2\n")
settled()
brain.interrupt()
claude.end()
settled()
assert not did and not said and not brain.busy, (did, said)
print("stop: ok")

fresh()
brain.ask("open notepad", "[Still talking] open notepad")
claude.say("> open notepad\n")
until(lambda: did)
brain.ask("open notepad and type hello", "[Finished] type hello", after=True)
assert len(claude.asked()) == 1, "the first part has to finish first"
claude.say(".")
claude.end()
assert until(lambda: len(claude.asked()) == 2) and "[Finished]" in json.dumps(claude.asked()[1]) and not said
claude.say("> type hello\nTyped.")
claude.end()
assert until(lambda: said == ["Typed."]) and did == ["open notepad", "type hello"]
print("the rest of a sentence: ok")

fresh()
reads[0] = "Send now"
brain.ask("okay, press the button on the right")  # "okay" is no yes when nothing was asked
claude.say("> click 1 2\nSent.")
claude.end()
assert until(lambda: len(claude.asked()) == 2) and not did and not said, "it may not send without asking"
claude.say("Should I send it?")
claude.end()
assert until(lambda: said == ["Should I send it?"])
brain.ask("No, don't.")
claude.say("> click 1 2\n")
claude.end()
assert until(lambda: len(claude.asked()) == 4) and not did
claude.say("Fine. Say yes and I'll send it.")
claude.end()
assert until(lambda: len(said) == 2)
brain.ask("Yes, send it.")
claude.say("> click 1 2\nSent.")
claude.end()
assert until(lambda: said[-1] == "Sent.") and did == ["click "]
brain.ask("click the thing")
claude.say("> click_text Delete account\n")
claude.end()
assert until(lambda: len(claude.asked()) == 7) and did == ["click "], "a yes counts once"
claude.say(".")
claude.end()
assert until(lambda: not brain.busy)
print("asks before sending: ok")

fresh()
brain.ask("click the thing")
claude.say("> think\n")
claude.end()
assert until(lambda: len(claude.asked()) == 2)
models = [m["request"]["model"] for m in claude.sent if m.get("request", {}).get("subtype") == "set_model"]
assert models == [Jarvis.QUICK, Jarvis.MODEL], models
claude.say("[off]")
claude.end()
assert until(lambda: not brain.busy) and brain.off
assert not until(lambda: "".join(said), 0.1)
print("handing over, and off: ok")

for text, want in {
    "> click 640 300": {"do": "click", "x": 640, "y": 300}, "click 640, 300": {"do": "click", "x": 640, "y": 300},
    "> click_text Edit @ 820 410": {"do": "click_text", "text": "Edit", "x": 820, "y": 410},
    "> wait_text Welcome back for 10 s": {"do": "wait_text", "text": "Welcome back", "amount": 10},
    "> type > quoted": {"do": "type", "text": "> quoted"}, "> scroll 5 5 -3": {"do": "scroll", "x": 5, "y": 5, "amount": -3},
    "Click Save to finish.": None, "open the menu and look": None, "> look": {"do": "look"},
}.items():
    assert lines.parse(text) == want, (text, lines.parse(text))
for text in ("> click here", "> delete everything", "> click 5", "> drag 1 2 3", "> "):
    try:
        raise AssertionError((text, lines.parse(text)))
    except lines.Bad:
        pass
print("lines: ok")

for words, want in {
    "Scroll down.": "Scroll down", "can you turn the volume up please": "Louder", "Go back.": "Back", "Click Settings.": "Click Settings",
    "Click the send button": None, "press delete": None, "Click buy now": None, "press enter": None, "Scroll down to the comments": None,
    "Copy this to my notes": None, "Open YouTube.": "Opening YouTube", "Open YouTube and play a song": None, "Stop": None, "Next tab": "Next tab",
}.items():
    got = orders.match(words)
    assert (got and got.shown) == want, (words, got and got.shown)
row = lambda *words: [(w, 10 * i, 0, 10 * i + 9, 9) for i, w in enumerate(words)]
assert len(eyes.exact([row("Settings"), row("Open", "Settings", "now")], "settings")) == 1
print("orders: ok")
if os.path.exists(pc.STOP):
    os.remove(pc.STOP)
