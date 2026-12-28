"""A whole spoken session through the real recogniser with a pretend Claude: request, correction, stop, end."""
import glob, os, subprocess, sys, tempfile, time, types, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import HeyClaude as H, Jarvis as J, overlay, pc

SAID = ["Hey Jarvis, make the poem about lilies.", "Actually make it about creepers instead.", "Stop.", "That's all."]
folder = tempfile.mkdtemp()
script = "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer;" \
         "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,'Sixteen','Mono');"
for n, t in enumerate(SAID):
    script += f"$s.SetOutputToWaveFile('{folder}\\{n}.wav',$f); $s.Speak('{t.replace(chr(39), chr(39) * 2)}');"
subprocess.run(["powershell", "-NoProfile", "-Command", script + "$s.Dispose()"], check=True)

rng = np.random.default_rng(1)
audio = [np.zeros(H.RATE)]
for f in sorted(glob.glob(folder + r"\*.wav")):
    with wave.open(f) as w:
        audio += [np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768 * 0.3, np.zeros(3 * H.RATE)]
audio = np.concatenate(audio)
audio = (audio + rng.normal(0, 0.0008, len(audio))).astype("f4")
hops = iter([audio[i:i + H.BLOCK] for i in range(0, len(audio) - H.BLOCK, H.BLOCK)])

events = []


class PretendBrain:
    busy = speaking = False
    log = staticmethod(lambda t: None)
    warm = staticmethod(lambda: None)

    guessed = None

    def guess(self, words):
        self.guessed = words

    def confirm(self):
        words, self.guessed = self.guessed, None
        self.ask(words)

    def drop(self):
        self.guessed = None

    def ask(self, words, prompt=None, after=False):
        self.busy = True
        events.append("ask: " + words)

    def interrupt(self):
        self.busy = False
        events.append("stop")


overlay.show = lambda *a: None
J.sound = lambda: None
ears, det = J.Ears(H.Detector.load), H.Detector()
while det.feed(np.concatenate([next(hops) for _ in range(4)]), False) != "jarvis":
    pass
slowest, heard = 0.0, []
hear = ears.hear


def timed(audio):
    global slowest
    t = time.time()
    out = hear(audio)
    slowest = max(slowest, time.time() - t)
    heard.append(f'{len(audio) / H.RATE:.1f} s: {out}')
    return out


ears.hear = timed
try:
    ended = J.converse(ears, PretendBrain(), det, lambda: next(hops), H.PHRASE["hey"].match,
                       call=types.SimpleNamespace(on=False, stop=lambda: None))
except StopIteration:
    ended = "NEVER"
print("heard:", *heard, "", sep="\n  ")
print("\n".join(events), "\nended:", ended, f"\nslowest recognition {slowest:.2f} s, including loading the model")
