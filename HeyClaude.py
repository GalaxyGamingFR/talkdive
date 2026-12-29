"""Say "hey Claude" to start T3 Code dictation, "bye Claude" to stop it and send the message.
Say "hey Jarvis, <request>" (or "yo Jarvis") to have something done on the PC (Jarvis.py).

Listens to the default mic and any other wired/built-in mic, and recognises speech on this PC
only (Moonshine). No audio is saved or sent. "Hey Jarvis" requests go to Claude as text, with screenshots. HeyClaude.log records triggers, errors, sound levels and the two words of any near miss ("hey clown").
DictationMute.exe holds F24 while T3 Code records, which is how this script knows the state.
"""
import atexit, faulthandler, os, queue, re, sys, time
import numpy as np
import sherpa_onnx
import Jarvis, agents, overlay, speech, system
from system import BACKSPACE, DICTATION, SEND, TO_END, MessageBox, is_recording, press

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, "model")
RATE = 16000
HOP = int(0.4 * RATE)      # check this often
BLOCK = RATE // 10         # audio arrives in blocks of this size
WINDOW = 2 * RATE          # look at this much audio
QUIET = 0.0003             # never recognise anything below this level...
OVER_NOISE = 2.5           # ...or below this many times the mic's own background noise
SKIP = ("headset", "hands-free", "steam streaming", "sound mapper")  # opening a Bluetooth mic ruins its audio
BLUETOOTH_MIC = ("airpods", "headset", "hands-free", "beats", "bose", "wh-1000", "wf-1000", "jabra", "galaxy buds", "bluetooth")
BUILTIN_MIC = ("macbook", "built-in", "internal microphone", "microphone array")
# Recognisers often write "Claude" as "cloud", so that counts too.
NAME = r"(?:claude?|clawd|clawed|clode?|cloud|clot|claw|klaude?|klode?|glaude?|glod|quad|quod)(?:'?s)?\b"
NEAR = re.compile(r"\b(?:hey|hay|hi|yo|bye|by|buy)\b[\s,.!?-]*[ckgqj]\w*|\bbike[\s,.!?-]*l\w*", re.I)  # logged to help tuning
PHRASE = {
    "hey": re.compile(r"\b(?:hey|hay|yo)\b[\s,.!?-]*" + NAME, re.I),
    # Said quickly, "bye Claude" runs together and comes out as "bike lod" / "bike loud".
    "bye": re.compile(r"\b(?:bye|by|buy)\b[\s,.!?-]*(?:god\b|clock\b|" + NAME + ")"
                      + r"|\bbi(?:ke|c|ck)[\s,.!?-]*(?:l[ao]u?w?e?d|lord|law)\b", re.I),
}

# The goodbye at the end of T3 Code's own transcript. The last one was just heard, so any spelling
# that starts like it counts ("byquad"); earlier repeats must clearly say "bye", so that
# "made by Claude. Bye Claude" keeps "made by Claude."
GOODBYE = re.compile(r"[\s,]*(?:\bbye[\s,.!?-]*(?:god\b|" + NAME + r")[\s,.!?-]*)*"
                     r"\b(?:(?:bye|by|buy)[\s,.!?-]*[cgkq]\w*|bi[\s,.!?-]+[cgkq]\w*|bi(?:ke|c|ck)[\s,.!?-]*l\w*)[\s,.!?-]*$", re.I)


def log(text):
    path = os.path.join(HERE, "HeyClaude.log")
    if os.path.exists(path) and os.path.getsize(path) > 200_000:
        os.remove(path)
    with open(path, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%dT%H:%M:%S  ") + text + "\n")


def leave_a_reason():
    """Python errors and native crashes go to HeyClaude.err.log (pythonw has nowhere to print them).
    "started" in the log with no "exited" after it means something killed this program."""
    sys.stderr = open(os.path.join(HERE, "HeyClaude.err.log"), "a", encoding="utf-8", buffering=1)
    faulthandler.enable(sys.stderr)
    log(f"started, process {os.getpid()}")
    atexit.register(log, "exited")


class Detector:
    """One per microphone; they can share one recogniser."""

    def __init__(self, asr=None, backup=None):
        self.asr = asr or self.load()
        self.backup = backup   # Jarvis.Ears: asked when the small model returns nothing
        self.empty = self.saved = 0  # how often that happened, and how often the backup then heard the phrase
        self.levels = []       # recent loudness, to estimate background noise
        self.loudest = 0.0     # since the last status line in the log
        self.checks = 0
        self.clear()

    @staticmethod
    def load(folder=MODEL):
        import settings
        p = lambda n: os.path.join(folder, n)
        provider = settings.get("asr_provider", "cpu")
        if os.path.exists(p("joiner.int8.onnx")) or os.path.exists(p("joiner.onnx")):  # Parakeet v2 or v3
            ext = ".int8.onnx" if os.path.exists(p("joiner.int8.onnx")) else ".onnx"
            kw = dict(encoder=p("encoder" + ext), decoder=p("decoder" + ext), joiner=p("joiner" + ext),
                      tokens=p("tokens.txt"), num_threads=4, model_type="nemo_transducer", provider=provider)
            try:
                return sherpa_onnx.OfflineRecognizer.from_transducer(**kw)
            except Exception:
                if provider == "cpu":
                    raise
                kw["provider"] = "cpu"
                return sherpa_onnx.OfflineRecognizer.from_transducer(**kw)
        return sherpa_onnx.OfflineRecognizer.from_moonshine(
            preprocessor=p("preprocess.onnx"), encoder=p("encode.int8.onnx"),
            uncached_decoder=p("uncached_decode.int8.onnx"),
            cached_decoder=p("cached_decode.int8.onnx"), tokens=p("tokens.txt"), num_threads=2)

    def clear(self):
        self.audio = np.zeros(0, "f4")
        self.pending = 0       # checks left in which a pause confirms a "bye Claude" just heard

    @staticmethod
    def wakes(text):
        return bool(PHRASE["hey"].search(text) or Jarvis.JARVIS.search(text))

    def feed(self, hop, recording):
        """Add one hop of audio; return "hey", "bye" or "jarvis" if it was just said."""
        self.audio = np.r_[self.audio, hop][-WINDOW:]
        self.levels = (self.levels + [float(np.sqrt(np.mean(hop ** 2)))])[-75:]  # ~30 s
        # Skip once the last ~0.8 s is silent: any phrase before that was already checked.
        level = max(self.levels[-2:])
        self.loudest = max(self.loudest, level)
        if level < max(QUIET, OVER_NOISE * min(self.levels)):
            done, self.pending = self.pending > 0, 0
            return "bye" if done else None
        self.checks += 1
        x = self.audio * min(300.0, 0.5 / max(1e-4, float(np.abs(self.audio).max())))
        s = self.asr.create_stream()
        s.accept_waveform(RATE, x)
        self.asr.decode_stream(s)
        text = s.result.text
        # The small model often returns nothing at all for a short "hey Claude" with silence around it.
        if not recording and not text.strip():
            self.empty += 1
            if self.backup:
                text = self.backup.glance(x)
                self.saved += self.wakes(text)
        elif not recording and self.backup and NEAR.search(text) and not self.wakes(text):
            again = self.backup.glance(x)  # the small model writes "hey Java" for "hey Jarvis"
            if self.wakes(again):
                self.saved += 1
                text = again
        found = PHRASE["bye" if recording else "hey"].search(text)
        if found and not recording:
            return "hey"
        if not recording and Jarvis.JARVIS.search(text):
            return "jarvis"
        # "Bye" sends the message, so it must be the last thing said, followed by a pause:
        # "made by Claude and then..." must not send half a sentence.
        if found:
            self.pending = 0 if re.search(r"\w", text[found.end():]) else 3
        if self.pending and self.levels[-1] < 0.3 * max(self.levels[-5:]):
            return "bye"
        self.pending = max(0, self.pending - 1)
        near = NEAR.search(text)
        if near and not found:
            log(f"near miss ({'recording' if recording else 'idle'}): {near[0]!r}")
        return None


def wait_recording(want, seconds):
    end = time.time() + seconds
    while time.time() < end and is_recording() != want:
        time.sleep(0.05)
    return is_recording() == want


def send_without_goodbye(box, patience=20):
    """Once the transcript is in, delete the closing "bye Claude" and send. Sends nothing if unsure."""
    end = time.time() + patience
    before = None
    while time.time() < end:  # finished, and unchanged between two looks
        now = box.text() if box.transcript_done() else None
        if now is not None and now == before:
            break
        before = now
        time.sleep(0.15)
    else:
        return "stopped, not sent: transcript did not finish or the cursor is not in the message box"
    keep = GOODBYE.sub("", before)
    if not keep.strip():
        note = "only a goodbye, nothing to send"
    else:
        note = "ok, sent" if keep != before else "ok, sent (no goodbye found in the text)"
    for _ in range(3):
        now = box.text()
        if now is None or not now.startswith(keep):
            return "stopped, not sent: the message changed unexpectedly"
        if now == keep:
            break
        box.press(*TO_END)
        for _ in range(len(now) - len(keep)):
            box.press(*BACKSPACE)
        time.sleep(0.2)
    if box.text() != keep:
        return "stopped, not sent: could not remove the goodbye"
    if keep.strip():
        error = box.press(*SEND)
        if error:
            return "stopped, not sent: " + error
    return note


def toggle(want):
    """Returns nothing; the log says how it went."""
    if want:
        result = press(DICTATION) or (
            "ok" if wait_recording(True, 3) else "pressed the shortcut but recording did not start")
    else:
        result = press(DICTATION) or (None if wait_recording(False, 3) else "could not stop recording")
        if not result:
            try:
                result = send_without_goodbye(MessageBox())
            except Exception as e:
                result = f"stopped, not sent: {type(e).__name__} {e}"
    log(("hey Claude: " if want else "bye Claude: ") + result)


def pick_mics(devices, default_name, allow_extra=True):
    """Choose safe input devices, avoiding Bluetooth headset mics that drop headphone audio to call quality."""
    valid = [(i, d) for i, d in enumerate(devices) if d["hostapi"] == 0 and d["max_input_channels"]]
    target_default = default_name
    if any(w in default_name.lower() for w in BLUETOOTH_MIC):
        builtin = next((d["name"] for _, d in valid if any(b in d["name"].lower() for b in BUILTIN_MIC)), None)
        if not builtin:
            builtin = next((d["name"] for _, d in valid
                            if not any(w in d["name"].lower() for w in (*SKIP, *BLUETOOTH_MIC))), None)
        if builtin:
            target_default = builtin
    chosen = []
    for i, d in valid:
        low = d["name"].lower()
        if d["name"] == target_default:
            chosen.append((i, d["name"]))
        elif allow_extra and not any(w in low for w in (*SKIP, *BLUETOOTH_MIC)):
            chosen.append((i, d["name"]))
    return chosen, target_default


def open_mics(sd, asr, blocks, streams, ears, heard):
    """Open the default mic plus other safe ones; returns {device index: (name, Detector)}.
    `heard` gets the time each one last sent audio."""
    def arrived(i, data):
        heard[i] = time.time()
        blocks.put((i, data[:, 0].copy()))

    mics = {}
    default = sd.query_devices(kind="input")["name"]
    chosen, effective = pick_mics(sd.query_devices(), default, system.extra_mics())
    for i, name in chosen:
        try:
            st = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK, device=i,
                                callback=lambda data, *_, i=i: arrived(i, data))
            heard[i] = time.time()
            st.start()
            streams.append(st)
            mics[i] = (name, Detector(asr, ears))
        except Exception as e:
            log(f"could not open {name}: {e}")
    if not mics:
        raise RuntimeError("no microphone")
    note = f" (default: {default}; avoided Bluetooth mic -> {effective})" if effective != default else f" (default: {default})"
    log("listening on " + ", ".join(n for n, _ in mics.values()) + note)
    return mics


def jarvis(ears, brain, mic, det, blocks):
    """A "hey Jarvis" session on that microphone, muted in Discord. Returns "hey" for "hey Claude"."""
    def hops():
        end = time.time() + 5
        while time.time() < end:
            i, hop = blocks.get(timeout=5)
            if i == mic:
                return hop
        raise RuntimeError("the microphone Jarvis was using went silent")  # or the user would stay muted

    muted = False

    def mute(on):
        nonlocal muted
        if on != muted:
            muted = on
            system.mute(on)
    try:
        return Jarvis.converse(ears, brain, det, hops, PHRASE["hey"].match, mute)
    finally:
        mute(False)


def listen(mics, blocks, ears, brain, heard):
    status = looked = time.time()
    plugged = system.mics()
    got = {j: [] for j in mics}
    while True:
        i, hop = blocks.get(timeout=5)
        got[i].append(hop)
        while not blocks.empty():  # catch up if we fell behind
            j, h = blocks.get()
            got[j].append(h)
        recording = is_recording()
        for j, hops in got.items():
            if sum(map(len, hops)) < HOP:
                continue
            got[j] = []
            said = mics[j][1].feed(np.concatenate(hops), recording)
            if said:
                if said == "jarvis":
                    said = jarvis(ears, brain, j, mics[j][1], blocks)
                if said:
                    toggle(said == "hey")
                for _, det in mics.values():
                    det.clear()
                while not blocks.empty():
                    blocks.get()
                got = {j: [] for j in mics}
                break
        # By when audio arrived, not when it was looked at: a slow PC is no reason to reopen the mics.
        for j in mics:
            if time.time() - heard[j] > 5:
                raise RuntimeError(f"{mics[j][0]} stopped sending audio")
        if time.time() - looked > 2:
            looked = time.time()
            if system.mics() != plugged:  # e.g. the wireless mic is back
                raise RuntimeError("a microphone was plugged in or out")
        if time.time() - status > 60:
            status = time.time()
            speech.rest()
            brain.rest()
            if any(det.checks for _, det in mics.values()):
                log("last minute: " + "; ".join(
                    f"{n} loudest {det.loudest:.4f}, checked {det.checks}x"
                    f" ({det.empty} empty, {det.saved} saved by the large model)" for n, det in mics.values()))
            for _, det in mics.values():
                det.loudest, det.checks, det.empty, det.saved = 0.0, 0, 0, 0


def main():
    import sounddevice as sd
    if not system.only_one("HeyClaude"):
        return
    leave_a_reason()
    system.permissions()
    asr, ears = Detector.load(), Jarvis.Ears(Detector.load)
    ears.warm()  # and it stays loaded: loading takes too long once "hey Claude" is being said
    brain = Jarvis.Brain(log)
    overlay.start()
    import settings
    if settings.get("agent_bridge", True):
        agents.start_server(log)
    while True:
        streams, blocks, heard, began = [], queue.Queue(), {}, time.time()
        try:
            listen(open_mics(sd, asr, blocks, streams, ears, heard), blocks, ears, brain, heard)
        except Exception as e:  # mic unplugged or stalled: reopen
            log(f"mic error, retrying: {type(e).__name__} {e}")
        for st in streams:
            st.close()
        time.sleep(1 if time.time() - began > 20 else 5)  # soon, unless it keeps failing
        sd._terminate(); sd._initialize()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"stopped: {type(e).__name__} {e}")
        raise
