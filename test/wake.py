"""Waking up without a microphone: a misheard name gets a second look, a slow PC is not a dead mic, a new mic is noticed."""
import os, queue, sys, threading, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import HeyClaude as H
H.log = lambda t: None


class Says:
    """Stands in for a speech model."""
    def __init__(self, text):
        self.text, self.result, self.looks = text, self, 0

    def create_stream(self):
        return self

    def accept_waveform(self, *_):
        pass

    def decode_stream(self, _):
        pass

    def glance(self, _):
        self.looks += 1
        return self.text


def feed(small, large, recording):
    big = Says(large)
    det = H.Detector(Says(small), big)
    det.feed(np.full(H.HOP, 1e-5, "f4"), recording)
    return det.feed(np.full(H.HOP, 0.1, "f4"), recording), big.looks


for small, large, recording, want in [
        ("Hey, Java", "Hey Jarvis", False, ("jarvis", 1)), ("hey, Joker", "Hey, Claude.", False, ("hey", 1)),
        ("Hey, guys", "Hey guys.", False, (None, 1)), ("Hey Jarvis", "x", False, ("jarvis", 0)),
        ("", "Hey Jarvis", False, ("jarvis", 1)), ("nice weather", "Hey Jarvis", False, (None, 0)),
        ("Hey, Java", "Hey Jarvis", True, (None, 0))]:
    got = feed(small, large, recording)
    assert got == want, (small, large, recording, got)
print("second look: ok")

# The large model may write the name wrong too. That is not a request: Jarvis must keep waiting for the real one.
J = H.Jarvis
for text, want in [
        ("Hey drivers", ""), ("Hey dry this", ""), ("Hey John.", ""), ("Hey, Jarvis.", ""), ("Hey service", ""),
        ("Hey drivers, open Discord.", "open Discord"), ("Hey dry this. What time is it?", "What time is it"),
        ("Hey, stop.", "Hey, stop"), ("Hey, join the call.", "Hey, join the call"), ("Hey, draw a circle.", "Hey, draw a circle"),
        ("Yeah, sure.", "Yeah, sure"), ("Open Discord.", "Open Discord"), ("Hey, can you open Discord?", "Hey, can you open Discord")]:
    assert J.request(text) == want, (text, J.request(text))


class Hears:
    asr, text = None, "Hey drivers"

    def hear(self, _):
        return self.text


J.overlay.show = lambda *_: None
ears = Hears()
loud, still = np.full(H.BLOCK, 0.1, "f4"), np.full(H.BLOCK, 1e-5, "f4")
rec = J.Recording(ears, np.full(H.RATE, 0.1, "f4"), 1e-5)
for _ in range(40):  # 4 s of thinking after the name
    assert rec.feed(still) is None and rec.likely() is None
ears.text = "Hey drivers. Open the second tab."
for _ in range(10):
    assert rec.feed(loud) is None
got = next(filter(None, (rec.feed(still) for _ in range(30))), None)
assert got == "Open the second tab", got
print("misheard name: ok, kept waiting for the request")


class Rest:
    def rest(self):
        pass


class Slow:
    """A detector that takes this long for each look."""
    checks = 0

    def __init__(self, wait):
        self.wait = wait

    def clear(self):
        pass

    def feed(self, *_):
        time.sleep(self.wait)


def run(wait, dead=None, plug=None, seconds=9):
    """(error, seconds) with which listen() ended, or None. Two mics, of which `dead` sends nothing."""
    began = time.time()
    H.is_recording = lambda: False
    H.system.mics = lambda: 3 if plug and time.time() - began > plug else 2
    blocks, heard, stop, end = queue.Queue(), {0: began, 1: began}, threading.Event(), []

    def send():
        while not stop.wait(0.1):
            for i in (0, 1):
                if i != dead:
                    heard[i] = time.time()
                    blocks.put((i, np.zeros(H.BLOCK, "f4")))

    def listen():
        try:
            H.listen({0: ("one", Slow(wait)), 1: ("two", Slow(wait))}, blocks, Rest(), Rest(), heard)
        except Exception as e:
            end.append((str(e), time.time() - began))
    threading.Thread(target=send, daemon=True).start()
    t = threading.Thread(target=listen, daemon=True)
    t.start()
    t.join(seconds)
    stop.set()
    return end[0] if end else None


got = run(6, seconds=14)
assert got is None, got
print("slow PC: ok, kept listening")
got = run(0, dead=1)
assert got and got[0] == "two stopped sending audio" and got[1] < 7, got
print("dead mic: ok, noticed")
got = run(0, plug=1)
assert got and "plugged" in got[0] and got[1] < 4.5, got
print(f"new mic: ok, noticed after {got[1] - 1:.1f} s")
sys.stdout.flush()
os._exit(0)
