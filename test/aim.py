"""Input must be refused when the window in front is not the one aimed at, and in T3 Code. Sends no input."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pc, tools
pc.glide = lambda x, y: None

NAMES = {4: "valorant-win64-shipping.exe", 1: "notepad.exe", 2: "t3 code (beta).exe", 3: "windowsterminal.exe"}
NOTEPAD, T3, TERMINAL = (10, 1), (20, 2), (30, 3)
sent, now = [], [NOTEPAD]
pc.send = lambda *a: sent.append(a)
pc.check_allowed = pc.done = lambda: None
pc.title = lambda h: "window"
pc.process_name = NAMES.get
pc.front = lambda: now[0]


def refused(s):
    sent.clear()
    try:
        tools.step(s)
    except ValueError:
        return True
    return False


TYPE = {"do": "type", "text": "hello there"}
tools.aim = NOTEPAD
assert not refused(TYPE) and len(sent) == 11
now[0] = T3
assert refused(TYPE) and not sent, "user switched to T3 Code"
assert refused({"do": "key", "text": "enter"}) and not sent
assert refused({"do": "click", "x": 1, "y": 1}) and not sent
tools.aim = T3
assert refused(TYPE) and not sent, "T3 Code on purpose"
now[0] = tools.aim = TERMINAL
assert refused(TYPE) and not sent, "terminal"
now[0] = tools.aim = NOTEPAD
assert refused({"do": "key", "text": "Win + R"}) and not sent
now[0] = tools.aim = (40, 4)
for s in (TYPE, {"do": "key", "text": "w"}, {"do": "click", "x": 1, "y": 1}, {"do": "scroll", "x": 1, "y": 1}):
    assert refused(s) and not sent, "a game with anti-cheat"
now[0] = NOTEPAD
tools.aim = None
assert refused(TYPE) and not sent, "nothing aimed at yet"
tools.aim = NOTEPAD


def switch_halfway(*a):
    sent.append(a)
    if len(sent) == 5:
        now[0] = T3


pc.send = switch_halfway
assert refused(TYPE) and len(sent) == 5, "user switched in the middle of a line"
print("aim ok")
