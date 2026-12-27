"""Everything in on_mac.py against a real Mac: it opens TextEdit, moves the mouse and types. Made for GitHub's test Macs.

  real_mac.py          everything except speech
  real_mac.py speech   the wake phrase and a request, spoken by the Mac's own voice (needs the models)
"""
import os, subprocess, sys, tempfile, time, traceback, wave
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
failed = []


def check(name):
    def run(fn):
        t = time.time()
        try:
            result = fn()
            print(f"ok    {name} ({time.time() - t:.2f} s) {'' if result is None else result}", flush=True)
        except (Exception, SystemExit):
            failed.append(name)
            print(f"FAIL  {name}\n{traceback.format_exc()}", flush=True)
    return run


def until(true, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if true():
            return
        time.sleep(0.1)
    raise AssertionError("did not happen in time")


if "speech" in sys.argv:
    import HeyClaude as H, Jarvis as J
    H.log = lambda t: print("     ", t)

    def spoken(text):
        f = os.path.join(tempfile.mkdtemp(), "a.wav")
        subprocess.run(["say", "-o", f, "--data-format=LEI16@16000", text], check=True)
        with wave.open(f) as w:
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("f4") / 32768 * 0.3
        x = np.r_[np.zeros(H.RATE), x, np.zeros(4 * H.RATE)]
        return (x + np.random.default_rng(1).normal(0, 0.0008, len(x))).astype("f4")

    asr, ears = H.Detector.load(), J.Ears(H.Detector.load)

    @check("hey Jarvis with a request")
    def _():
        det, x = H.Detector(asr, ears), spoken("Hey Jarvis, open the calculator.")
        for i in range(0, len(x) - H.HOP, H.HOP):
            if det.feed(x[i:i + H.HOP], False) == "jarvis":
                break
        else:
            raise AssertionError("not woken up")
        rec = J.Recording(ears, det.audio, min(det.levels))
        for k in range(i + H.HOP, len(x) - H.BLOCK, H.BLOCK):
            said = rec.feed(x[k:k + H.BLOCK])
            if said is not None:
                assert "calculator" in said.lower(), said
                return said
        raise AssertionError("the request never ended")

    @check("Kokoro voice")
    def _():
        import speech
        made = [len(a) / rate for a, rate in speech.make("Hello from a Mac.")]
        assert sum(made) > 0.5, made
        return f"{sum(made):.1f} s of speech"
    sys.exit(len(failed))

import on_mac, overlay, pc, tools
print("macOS", ".".join(map(str, __import__("platform").mac_ver()[0].split("."))), "monitors", pc.monitors())
print("accessibility", on_mac.AX.AXIsProcessTrusted(), "screen", on_mac.Quartz.CGPreflightScreenCaptureAccess())
AREA = pc.monitors()[0]


@check("screenshot")
def _():
    img = pc.grab(AREA)
    assert img.size == (AREA[2] - AREA[0], AREA[3] - AREA[1]) and np.asarray(img).std() > 1, "blank"
    img.save("mac-1-start.png")
    t = time.time()
    for _ in range(10):
        pc.glance(AREA)
    return f"{img.size}, then {(time.time() - t) / 10 * 1000:.0f} ms each"


@check("mouse")
def _():
    pc.glide(400, 300)
    time.sleep(0.1)
    assert pc.cursor() == (400, 300), pc.cursor()


@check("own input does not count as the user's")
def _():
    pc.send(*pc.key_events(["shift"])[0], *pc.key_events(["shift"])[1])
    pc.done()
    assert pc.idle_ms(pc.state()["ours"]) > 1200, pc.idle_ms(pc.state()["ours"])
    q = on_mac.Quartz  # a movement at the level of the hardware stands in for the user
    q.CGEventPost(q.kCGHIDEventTap, q.CGEventCreateMouseEvent(None, q.kCGEventMouseMoved, (450, 300), 0))
    time.sleep(0.2)
    assert pc.idle_ms(pc.state()["ours"]) < 1200, pc.idle_ms(pc.state()["ours"])
    time.sleep(1.3)


@check("open TextEdit by name")
def _():
    out, bad = tools.computer([{"do": "open", "text": "text edit"}])
    assert not bad, out[0]["text"]
    until(lambda: pc.process_name(pc.front()[1]) == "textedit")
    return out[0]["text"]


@check("new document, type, read it back from the screen")
def _():
    out, bad = tools.computer([{"do": "key", "text": "cmd+n"}, {"do": "wait", "amount": 2}])
    assert not bad, out[0]["text"]
    if not pc.front()[0]:
        raise AssertionError("no window")
    out, bad = tools.computer([{"do": "type", "text": "Zebra Lantern\nwalrus é ✓"}, {"do": "wait_text", "text": "Zebra Lantern", "amount": 8}])
    pc.grab(AREA).save("mac-2-typed.png")
    assert not bad, out[0]["text"]
    app = on_mac.AX.AXUIElementCreateApplication(pc.front()[1])
    text = on_mac._ask(on_mac._ask(app, "AXFocusedUIElement"), "AXValue")
    assert text and text.lower() == "zebra lantern\nwalrus é ✓", repr(text)  # TextEdit adds capitals
    return out[0]["text"]


@check("click on a word, double click selects it, typing replaces it")
def _():
    x, y = tools.locate({"do": "wait_text", "text": "Lantern"}, 5)
    pc.glide(x, y)
    pc.press_mouse("double")
    time.sleep(0.3)
    out, bad = tools.computer([{"do": "type", "text": "Castle"}, {"do": "wait_text", "text": "Zebra Castle", "amount": 5}])
    assert not bad, out[0]["text"]


@check("drag selects text")
def _():
    x, y = tools.locate({"do": "wait_text", "text": "Zebra"}, 5)
    pc.see()
    s = pc.state()["shot"]
    at = lambda px, py: ((px - s["left"]) / s["scale"], (py - s["top"]) / s["scale"])
    (a, b), (c, d) = at(x - 15, y), at(x + 70, y)
    out, bad = tools.computer([{"do": "drag", "x": a, "y": b, "to_x": c, "to_y": d}])
    assert not bad, out[0]["text"]
    app = on_mac.AX.AXUIElementCreateApplication(pc.front()[1])
    picked = on_mac._ask(on_mac._ask(app, "AXFocusedUIElement"), "AXSelectedText")
    assert picked and "Castle" in picked, repr(picked)


@check("typing into the Terminal is refused")
def _():
    out, bad = tools.computer([{"do": "open", "text": "terminal"}, {"do": "wait", "amount": 2}, {"do": "type", "text": "echo no"}])
    assert bad and "blocked" in out[0]["text"], out[0]["text"]


@check("go back to TextEdit by window title")
def _():
    part = next(t for _, t in pc.windows() if "TextEdit" in t)
    out, bad = tools.computer([{"do": "focus", "text": part}])
    assert not bad and pc.process_name(pc.front()[1]) == "textedit", out[0]["text"]
    return part


@check("a letter with cmd does not type it")
def _():
    out, bad = tools.computer([{"do": "key", "text": "cmd+a"}, {"do": "key", "text": "backspace"}])
    assert not bad, out[0]["text"]
    app = on_mac.AX.AXUIElementCreateApplication(pc.front()[1])
    assert not on_mac._ask(on_mac._ask(app, "AXFocusedUIElement"), "AXValue")


@check("live video notices movement")
def _():
    out, bad = tools.computer([{"do": "watch", "amount": 1.5}])
    assert not bad and len(out) == 4, [c.get("text") for c in out]


@check("orb, caption and drawings: shown, but not in screenshots; no focus taken")
def _():
    before = pc.front()[1]
    clean = np.asarray(pc.grab(AREA), int)
    overlay.start()
    time.sleep(3)
    overlay.set_session(True)
    overlay.show("listening", "Testing the caption")
    overlay.draw([AREA[0], AREA[1], AREA[2], AREA[3]], [{"kind": "box", "x": 300, "y": 300, "to_x": 700, "to_y": 500, "color": "purple"}], 20)
    time.sleep(2)
    subprocess.run(["screencapture", "-x", "mac-3-overlay.png"], check=True)
    on_mac._filters.clear()
    hidden = np.asarray(pc.grab(AREA), int)
    pc.grab(AREA).save("mac-4-hidden.png")
    os.environ["JARVIS_SHOW_IN_SCREENSHOTS"] = "1"
    on_mac._filters.clear()
    shown = np.asarray(pc.grab(AREA), int)
    del os.environ["JARVIS_SHOW_IN_SCREENSHOTS"]
    on_mac._filters.clear()
    purple = lambda a: int((abs(a - np.array([0x8e, 0x6f, 0xd8])).max(axis=2) < 30).sum())
    assert purple(shown) > purple(clean) + 1000, ("not on the screen", purple(clean), purple(shown))
    assert purple(hidden) < purple(clean) + 300, ("Claude would see it", purple(clean), purple(hidden))
    assert pc.front()[1] == before, "took the focus"


@check("Esc twice ends the session")
def _():
    for _ in range(2):
        down, up = pc.key_events(["esc"])
        pc.send(*down)
        time.sleep(0.12)
        pc.send(*up)
        time.sleep(0.2)
    assert overlay.ended.wait(3)
    until(lambda: os.path.exists(pc.STOP), 2)
    os.remove(pc.STOP)


@check("who uses the microphone")
def _():
    return f"{on_mac.mic_users()}, devices {on_mac.mics()}"


@check("plain voice, and stopping it")
def _():
    t = time.time()
    on_mac.plain_voice("This is a rather long sentence that will be cut off in the middle.", lambda: time.time() - t > 0.8)
    assert time.time() - t < 3


@check("the listener loads, and says what is missing")
def _():
    import HeyClaude, callcheck
    assert HeyClaude.press(HeyClaude.DICTATION) == "window not found"  # T3 Code is not on this Mac
    on_mac.permissions()


print("FAILED: " + ", ".join(failed) if failed else "all ok")
sys.exit(len(failed))
