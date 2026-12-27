"""Say "hey Claude" to start T3 Code dictation, "bye Claude" to stop it and send the message.
Say "hey Jarvis, <request>" (or "yo Jarvis") to have something done on the PC (Jarvis.py).

Listens to the default mic and any other wired/built-in mic, and recognises speech on this PC
only (Moonshine). No audio is saved or sent. "Hey Jarvis" requests go to Claude as text, with screenshots. HeyClaude.log records triggers, errors, sound levels and the two words of any near miss ("hey clown").
DictationMute.exe holds F24 while T3 Code records, which is how this script knows the state.
"""
import ctypes, os, queue, re, sys, time
from ctypes import wintypes
import numpy as np
import sherpa_onnx
import Jarvis, overlay, speech

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, "model")
RATE = 16000
HOP = int(0.4 * RATE)      # check this often
BLOCK = RATE // 10         # audio arrives in blocks of this size
WINDOW = 2 * RATE          # look at this much audio
QUIET = 0.0003             # never recognise anything below this level...
OVER_NOISE = 2.5           # ...or below this many times the mic's own background noise
SKIP = ("headset", "hands-free", "steam streaming", "sound mapper")  # opening a Bluetooth mic ruins its audio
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

user32 = ctypes.WinDLL("user32")
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetForegroundWindow.restype = wintypes.HWND
kernel32.OpenProcess.restype = wintypes.HANDLE


def log(text):
    path = os.path.join(HERE, "HeyClaude.log")
    if os.path.exists(path) and os.path.getsize(path) > 200_000:
        os.remove(path)
    with open(path, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%dT%H:%M:%S  ") + text + "\n")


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
        p = lambda n: os.path.join(folder, n)
        if os.path.exists(p("joiner.int8.onnx")):  # Parakeet, the large model
            return sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=p("encoder.int8.onnx"), decoder=p("decoder.int8.onnx"), joiner=p("joiner.int8.onnx"),
                tokens=p("tokens.txt"), num_threads=4, model_type="nemo_transducer")
        return sherpa_onnx.OfflineRecognizer.from_moonshine(
            preprocessor=p("preprocess.onnx"), encoder=p("encode.int8.onnx"),
            uncached_decoder=p("uncached_decode.int8.onnx"),
            cached_decoder=p("cached_decode.int8.onnx"), tokens=p("tokens.txt"), num_threads=2)

    def clear(self):
        self.audio = np.zeros(0, "f4")
        self.pending = 0       # checks left in which a pause confirms a "bye Claude" just heard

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
                self.saved += bool(PHRASE["hey"].search(text) or Jarvis.JARVIS.search(text))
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


def is_recording():
    return user32.GetAsyncKeyState(0x87) < 0


def process_name(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    ok = kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(h), 0, buf, ctypes.byref(n))
    kernel32.CloseHandle(wintypes.HANDLE(h))
    return os.path.basename(buf.value) if ok else ""


def find_window(exe_prefix):
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if process_name(pid.value).lower().startswith(exe_prefix.lower()):
                found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    return found[0] if found else None


def key(vk, up=False):
    user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0), 2 if up else 0, 0)


DICTATION = (0x11, 0x10, 0x44)  # Ctrl+Shift+D: start or stop
SEND = (0x0D,)                  # Enter


def press(keys, exe_prefix="T3 Code"):
    """Focus T3 Code and tap the keys. Never types into another window."""
    hwnd = find_window(exe_prefix)
    if not hwnd:
        return "window not found"
    if user32.GetForegroundWindow() != hwnd:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        key(0xE8); key(0xE8, True)  # unassigned key: lets Windows accept the focus change
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.25)
        if user32.GetForegroundWindow() != hwnd:
            return "Windows refused to focus the window"
    for vk in keys:
        key(vk)
    time.sleep(0.05)
    for vk in reversed(keys):
        key(vk, True)
    return None


def wait_recording(want, seconds):
    end = time.time() + seconds
    while time.time() < end and is_recording() != want:
        time.sleep(0.05)
    return is_recording() == want


class MessageBox:
    """T3 Code's message box, read through Windows accessibility (no clipboard)."""

    def __init__(self):
        import comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        self.U = U
        self.uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        self.window = self.uia.ElementFromHandle(find_window("T3 Code"))
        # The mic button only has this name when dictation is completely finished.
        self.idle = self.uia.CreatePropertyCondition(U.UIA_NamePropertyId, "Start voice input")

    def transcript_done(self):
        return bool(self.window.FindFirst(self.U.TreeScope_Descendants, self.idle))

    def text(self):
        """Text of the message box, or None if the cursor is somewhere else."""
        e = self.uia.GetFocusedElement()
        if "composer-tiptap" not in (e.CurrentClassName or ""):
            return None
        p = e.GetCurrentPattern(self.U.UIA_TextPatternId)
        t = p.QueryInterface(self.U.IUIAutomationTextPattern).DocumentRange.GetText(-1)
        return t.replace("\r", "").rstrip("\n")

    def press(self, *keys):
        return press(keys)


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
        box.press(0x11, 0x23)  # Ctrl+End
        for _ in range(len(now) - len(keep)):
            box.press(0x08)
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


def open_mics(sd, asr, blocks, streams, ears=None):
    """Open the default mic plus other safe ones; returns {device index: (name, Detector)}."""
    mics = {}
    default = sd.query_devices(kind="input")["name"]
    for i, d in enumerate(sd.query_devices()):
        if d["hostapi"] != 0 or not d["max_input_channels"]:
            continue
        if d["name"] != default and any(w in d["name"].lower() for w in SKIP):
            continue
        try:
            st = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK, device=i,
                                callback=lambda data, *_, i=i: blocks.put((i, data[:, 0].copy())))
            st.start()
            streams.append(st)
            mics[i] = (d["name"], Detector(asr, ears))
        except Exception as e:
            log(f"could not open {d['name']}: {e}")
    if not mics:
        raise RuntimeError("no microphone")
    log("listening on " + ", ".join(n for n, _ in mics.values()) + f" (default: {default})")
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
            key(0x87, not on)  # F24, like DictationMute.exe
    try:
        return Jarvis.converse(ears, brain, det, hops, PHRASE["hey"].match, mute)
    finally:
        mute(False)


def listen(mics, blocks, ears, brain):
    seen = dict.fromkeys(mics, time.time())
    status = time.time()
    plugged = ctypes.windll.winmm.waveInGetNumDevs()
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
            seen[j] = time.time()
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
                seen = dict.fromkeys(mics, time.time())
                got = {j: [] for j in mics}
                break
        if time.time() - min(seen.values()) > 5:
            raise RuntimeError("a microphone stopped sending audio")
        if time.time() - status > 60:
            status = time.time()
            if ctypes.windll.winmm.waveInGetNumDevs() != plugged:  # e.g. the wireless mic is back
                raise RuntimeError("a microphone was plugged in or out")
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
    mutex = kernel32.CreateMutexW(None, False, "HeyClaude")
    if ctypes.get_last_error() == 183:
        return
    asr, ears = Detector.load(), Jarvis.Ears(Detector.load)
    ears.warm()  # and it stays loaded: loading takes too long once "hey Claude" is being said
    brain = Jarvis.Brain(log)
    overlay.start()
    while True:
        streams, blocks = [], queue.Queue()
        try:
            listen(open_mics(sd, asr, blocks, streams, ears), blocks, ears, brain)
        except Exception as e:  # mic unplugged or stalled: reopen
            log(f"mic error, retrying: {type(e).__name__} {e}")
        for st in streams:
            st.close()
        time.sleep(5)
        sd._terminate(); sd._initialize()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"stopped: {type(e).__name__} {e}")
        raise
