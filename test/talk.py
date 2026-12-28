"""Does it start on the first part while the user is still talking? Real-time speech, pretend Claude and apps."""
import os, subprocess, sys, tempfile, time, types, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import HeyClaude as H, Jarvis as J, overlay, pc

SAID = ["Open notepad and then go to the settings page and find the volume slider for the music.",
        "Find the cheapest television on this page and then put a big yellow label on top of it for me please.",
        "Make the poem about lilies and creepers and a small green house by the sea."]
folder = tempfile.mkdtemp()
script = "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer;" \
         "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,'Sixteen','Mono');"
for n, t in enumerate(SAID):
    script += f"$s.SetOutputToWaveFile('{folder}\\{n}.wav',$f); $s.Speak('{t}');"
subprocess.run(["powershell", "-NoProfile", "-Command", script + "$s.Dispose()"], check=True)
quiet = lambda s: np.zeros(int(s * H.RATE))
audio, spoken, at = [quiet(1)], [], 1.0
for n in range(len(SAID)):
    with wave.open(f"{folder}\\{n}.wav") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768 * 0.3
    spoken.append((at, at + len(x) / H.RATE))
    audio += [x, quiet(3)]
    at += len(x) / H.RATE + 3
audio = np.concatenate(audio)
audio = (audio + np.random.default_rng(1).normal(0, 0.0008, len(audio))).astype("f4")
began = [0]
clock = lambda: time.time() - began[0]


def hops():
    began[0] = time.time()
    for i in range(0, len(audio) - H.BLOCK, H.BLOCK):
        time.sleep(max(0, (i + H.BLOCK) / H.RATE - clock()))
        yield audio[i:i + H.BLOCK]


class PretendBrain:
    busy = speaking = False
    log = staticmethod(lambda t: None)
    warm = staticmethod(lambda: None)

    guessed = None

    def guess(self, words):
        self.guessed = words
        events.append((clock(), "started early: " + words))

    def confirm(self):
        words, self.guessed = self.guessed, None
        self.ask(words)

    def drop(self):
        self.guessed = None

    def ask(self, words, prompt=None, after=False):
        events.append((clock(), "ask: " + (prompt or words)))

    def interrupt(self):
        pass


events = []
overlay.show = lambda *a: None
J.sound = lambda: None
pc.open_app = lambda name: events.append((clock(), "OPENED " + name)) or name
ears = J.Ears(H.Detector.load)
ears.warm()
det = H.Detector()
det.feed(np.zeros(H.HOP, "f4") + 0.0005, False)
stream = hops()
try:
    J.converse(ears, PretendBrain(), det, lambda: next(stream), H.PHRASE["hey"].match,
               call=types.SimpleNamespace(on=False, stop=lambda: None))  # whatever Discord is doing right now
except StopIteration:
    pass
for n, (a, b) in enumerate(spoken):
    print(f"\n{SAID[n]}   ({b - a:.1f} s long)")
    for t, what in events:
        if a <= t < b + 3:
            print(f"  {t - b:+.1f} s from the end of speech: {what!r}")
