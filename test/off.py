"""Turning Jarvis off: what counts as "turn off", and whether the user is unmuted in time, also during a call.

  off.py words    only the phrases (instant)
  off.py "in a call"   the phrases and that session only (several can run side by side)
  off.py          the phrases, then whole spoken sessions with a pretend Claude, a pretend call and a pretend mute key
"""
import os, subprocess, sys, tempfile, types, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import HeyClaude as H, Jarvis as J, overlay

PHRASES = {
    "off": ["Can you turn off? Okay, thank you. Thank you, thank you, thank you", "Turn off.", "Jarvis, turn off", "Turn yourself off please.",
            "Okay, shut down", "go away", "Stop listening.", "Unmute me", "leave me alone, bro", "close Jarvis", "Can you please turn off now?"],
    "end": ["Bye, Claude", "By Claude", "By, Jarvis.", "Bye, Jarvis.", "Bye Jarvis", "Goodbye.", "That's all.", "That\u2019s it, thanks", "Thank you", "I'm done", "Okay bye bye"],
    None: ["Turn off the lights", "Can you turn off the music?", "Turn it off", "Turn down", "Shut down Minecraft", "That's it, now open Discord",
           "Close the window", "Stop", "Yes", "", "you", "Hey Jarvis", "Hey, Jarvis.", "say bye to my friend", "made by a friend", "buy a sword", "Is it", "Thank you for the message, send it",
           "go to sleep mode settings", "I'm good at soccer"]}
bad = [(t, want, J.leaving(t)) for want, texts in PHRASES.items() for t in texts if J.leaving(t) != want]
print("phrases:", "FAILED " + repr(bad) if bad else "ok")
if "words" in sys.argv:
    sys.exit(bool(bad))

# name: (what is said, seconds of quiet after each), second the call starts (None: no call), seconds Claude works,
# second of Esc, how many requests may reach Claude
CASES = {
    "turn off": ([("Hey Jarvis, make the poem about lilies.", 4), ("Can you turn off? Okay, thank you.", 3), ("So anyway my friends, how are you?", 3)],
                 None, 1, None, 1),
    "bye claude": ([("Hey Jarvis, make the poem about lilies.", 4), ("Bye Claude.", 3), ("So anyway my friends, how are you?", 3)], None, 1, None, 1),
    "bye jarvis": ([("Hey Jarvis, make the poem about lilies.", 4), ("Bye Jarvis.", 3), ("So anyway my friends, how are you?", 3)], None, 1, None, 1),
    "in a call": ([("Hey Jarvis, make the poem about lilies.", 1.5), ("So anyway my friends, how are you all doing?", 0.3),
                   ("I was thinking we could play some soccer.", 9)], 0, 3, None, 1),
    "call starts later": ([("Hey Jarvis, make the poem about lilies.", 3), ("Hello everyone, how are you all doing today?", 0.3),
                           ("I was thinking we could play some soccer.", 9)], 5, 1, None, 1),
    "stop in a call": ([("Hey Jarvis, make the poem about lilies.", 2), ("Hey Jarvis, stop.", 6)], 0, 60, None, 1),
    "escape": ([("Hey Jarvis, make the poem about lilies.", 1), ("So anyway my friends, how are you all doing?", 6)], None, 60, 5, 1),
}
CASES = {n: c for n, c in CASES.items() if not sys.argv[1:] or n in sys.argv[1:]}
folder = tempfile.mkdtemp()
said = sorted({t for c in CASES.values() for t, _ in c[0]})
script = "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer;" \
         "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,'Sixteen','Mono');"
for n, t in enumerate(said):
    script += f"$s.SetOutputToWaveFile('{folder}\\{n}.wav',$f); $s.Speak('{t}');"
subprocess.run(["powershell", "-NoProfile", "-Command", script + "$s.Dispose()"], check=True)
clips = {}
for n, t in enumerate(said):
    with wave.open(f"{folder}\\{n}.wav") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768 * 0.3
    loud = np.flatnonzero(abs(x) > 0.003)
    clips[t] = x[loud[0]:loud[-1]]

shown = []
overlay.show = lambda kind, text: shown.append(text)
J.sound = lambda: None
J.background = lambda fn, *args: None
J.reel.Reel = lambda *a: types.SimpleNamespace(touch=lambda: None, stop=lambda: None)
asr, ears = H.Detector.load(), J.Ears(H.Detector.load)
H.log = lambda t: None


def play(lines, call_at, work, esc_at):
    """Runs on the clock of the audio, not real time."""
    rng, now, events = np.random.default_rng(1), 0.0, []
    audio = np.concatenate([np.zeros(H.RATE)] + [p for t, q in lines for p in (clips[t], np.zeros(int(q * H.RATE)))])
    audio = (audio + rng.normal(0, 0.0008, len(audio))).astype("f4")
    call = types.SimpleNamespace(on=False, stop=lambda: None)

    class Brain:
        speaking = off = False
        until = 0.0
        log = staticmethod(lambda t: None)
        warm = None

        @property
        def busy(self):
            return now < self.until

        guessed = None

        def guess(self, words):
            self.guessed = words

        def confirm(self):
            words, self.guessed = self.guessed, None
            self.ask(words)

        def drop(self):
            self.guessed = None

        def ask(self, words, prompt=None, after=False):
            self.until = now + work
            events.append((round(now, 1), "ask: " + words))

        def interrupt(self):
            self.until = 0.0
            events.append((round(now, 1), "interrupt"))

    def hops():
        nonlocal now
        for i in range(0, len(audio) - H.BLOCK, H.BLOCK):
            now = i / H.RATE
            call.on = call_at is not None and now >= call_at
            if esc_at and now >= esc_at:
                overlay.ended.set()
            yield audio[i:i + H.BLOCK]

    J.time = types.SimpleNamespace(time=lambda: 1e9 + now, strftime=lambda *a: "")
    source, det = hops(), H.Detector(asr)
    muted = [None]

    def mute(on):
        if on != muted[0]:
            muted[0] = on
            events.append((round(now, 1), "muted" if on else "UNMUTED"))
    try:
        while det.feed(np.concatenate([next(source) for _ in range(4)]), False) != "jarvis":
            pass
        J.converse(ears, Brain(), det, lambda: next(source), H.PHRASE["hey"].match, mute, call)
        events.append((round(now, 1), "ended"))
    except StopIteration:
        events.append((round(now, 1), "NEVER ENDED"))
    return events


for name, (lines, call_at, work, esc_at, asks) in CASES.items():
    events = play(lines, call_at, work, esc_at)
    got = [e for _, e in events]
    heard = [e for e in got if e.startswith("ask")]
    ok = got[-1] == "ended" and "UNMUTED" in got and len(heard) == asks and ("stop" not in name or "interrupt" in got)
    bad += [] if ok else [name]
    print(f"{name}: {'ok' if ok else 'FAILED'}", *events, sep="\n    ")
sys.exit(bool(bad))
