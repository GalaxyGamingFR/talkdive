"""Jarvis's voice: ElevenLabs, a very natural voice made on their servers.

  speech.py                        list the voices
  speech.py george "text"          hear one
  speech.py local:george "text"    hear one of the free voices that run on this PC (Kokoro)
Change CLOUD_VOICE to pick another. Without internet, or when the month's free characters are used up, Kokoro speaks
(VOICE). If that goes wrong too, pc.say falls back to the Windows voice.
"""
import http.client, json, os, queue, re, sys, threading, time
import settings

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.join(HERE, "voice")
SUPERTONIC_FOLDER = os.path.join(HERE, "voice-supertonic")
KEYS = settings.path("elevenlabs_env", ".env")  # a file with ELEVENLABS_API_KEY=...
CLOUD_VOICE, CLOUD_MODEL, CLOUD_RATE = "george", "eleven_v4_turbo", 24000
# Free accounts can only use these standard voices, not the ones from the voice library.
CLOUD = {"george": "JBFqnCBsd6RMkjVDRZzb", "daniel": "onwK4e9ZLuTAKqWW03F9",  # British men
         "alice": "Xb7hH8MSUJpSbSDYk0k2", "lily": "pFZP5JQG7iQjIQuC4Bku",     # British women
         "brian": "nPczCjzI2devNBz1zQrb", "eric": "cjVigY5qzO86Huf0OWal", "roger": "CwhRBWXzGAHq8TQ4Fs17",
         "chris": "iP95p4xoKVk53GoZ742B", "will": "bIHbv24MWmeRgasZH58o", "bella": "hpp4J3VqNfWAUOO0d1Us",
         "sarah": "EXAVITQu4vr4xnSDxMaL", "river": "SAz9YHcvj6GT2YYXdXww"}   # American
VOICE, SPEED = settings.get("local_voice", "george"), float(settings.get("tts_speed", 1.1))
SUPERTONIC_VOICES = {"f1": 0, "f2": 1, "f3": 2, "f4": 3, "f5": 4,
                     "m1": 5, "m2": 6, "m3": 7, "m4": 8, "m5": 9}
VOICES = {"alloy": 0, "aoede": 1, "bella": 2, "heart": 3, "jessica": 4, "kore": 5, "nicole": 6, "nova": 7, "river": 8,
          "sarah": 9, "sky": 10, "adam": 11, "echo": 12, "eric": 13, "fenrir": 14, "liam": 15, "michael": 16,
          "onyx": 17, "puck": 18,  # up to here American, from here British
          "alice": 20, "emma": 21, "isabella": 22, "lily": 23, "daniel": 24, "fable": 25, "george": 26, "lewis": 27}
# The Kokoro model silently leaves out words it has no pronunciation for, so spell those with words it knows.
SAY_AS = {"github": "git hub",
          "youtube": "you tube", "tiktok": "tick tock", "ok": "okay"}
LETTERS = dict(zip("abcdefghijklmnopqrstuvwxyz", "ay bee see dee ee eff gee aitch eye jay kay ell em en oh pee cue are "
                                                 "ess tee you vee double-you ex why zed".split()))
_line, _skip_until = None, 0.0   # an open connection to ElevenLabs; when to try it again after a failure
_lock, _tts, _backend, _known, _used = threading.Lock(), None, None, set(), 0.0


def log(text):
    with open(os.path.join(HERE, "HeyClaude.log"), "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%dT%H:%M:%S  ") + text + "\n")


def key():
    if os.environ.get("ELEVENLABS_API_KEY"):
        return os.environ["ELEVENLABS_API_KEY"]
    try:
        with open(KEYS, encoding="utf-8-sig") as f:
            found = re.search(r"^\s*ELEVENLABS_API_KEY\s*=\s*[\"']?([^\s\"']+)", f.read(), re.M)
        return found[1] if found else None
    except OSError:
        return None


def connect():
    line = http.client.HTTPSConnection("api.elevenlabs.io", timeout=4)
    line.connect()
    return line


def warm():
    """Get ready to speak: connect to ElevenLabs, or load Kokoro if that can't be used."""
    global _line
    if key() and time.time() >= _skip_until:
        try:
            _line = connect()
            return
        except OSError:
            pass
    load()


def cloud(text, voice=None):
    """Yields (samples, rate) while ElevenLabs is still speaking the rest."""
    global _line
    import numpy as np
    text = re.sub(r"https?://(?:www\.)?([^\s/]+)\S*", r"\1", text)
    text = " ".join(re.sub(r"[*_`#|<>\[\]{}~\\]+", " ", text).split())  # [..] would be taken as acting directions
    body = json.dumps({"text": text, "model_id": CLOUD_MODEL})
    line, _line = _line, None
    for fresh in (False, True):
        try:
            line = connect() if fresh or not line else line
            line.request("POST", f"/v1/text-to-speech/{CLOUD[voice or CLOUD_VOICE]}/stream?output_format=pcm_{CLOUD_RATE}",
                         body, {"xi-api-key": key(), "Content-Type": "application/json"})
            answer = line.getresponse()
            break
        except (OSError, http.client.HTTPException):  # it closes a connection that was idle for a while
            line.close() if line else None
            if fresh:
                raise
    done = False
    try:
        if answer.status != 200:
            raise RuntimeError(f"ElevenLabs {answer.status}: {answer.read(300).decode(errors='replace')}")
        while data := answer.read(CLOUD_RATE // 5):  # 0.1 s
            yield np.frombuffer(data[:len(data) // 2 * 2], "<i2").astype("f4") / 32768, CLOUD_RATE
        done = True
    finally:
        if done:
            _line = line
        else:
            line.close()


def _pick_onnx(folder, stem):
    for suffix in (".int8.onnx", ".onnx"):
        path = os.path.join(folder, stem + suffix)
        if os.path.exists(path):
            return path
    return ""


def _supertonic_folder():
    """Folder containing Supertonic-3 ONNX weights, if installed."""
    candidates = [settings.path("tts_model"), SUPERTONIC_FOLDER, FOLDER]
    for folder in candidates:
        if folder and os.path.exists(os.path.join(folder, "tts.json")) and _pick_onnx(folder, "vocoder"):
            return folder
    return None


def _supertonic_sid(voice):
    name = (voice or VOICE or "m1").lower()
    if name in SUPERTONIC_VOICES:
        return SUPERTONIC_VOICES[name]
    if name.isdigit():
        return max(0, min(9, int(name)))
    # Map Kokoro female voice names to F1 and male/default names to M1.
    female = {"alloy", "aoede", "bella", "heart", "jessica", "kore", "nicole", "nova", "river",
              "sarah", "sky", "alice", "emma", "isabella", "lily"}
    return 0 if name in female else 5


def _load_supertonic(s, folder):
    p = lambda n: os.path.join(folder, n)
    st = s.OfflineTtsSupertonicModelConfig(
        duration_predictor=_pick_onnx(folder, "duration_predictor"),
        text_encoder=_pick_onnx(folder, "text_encoder"),
        vector_estimator=_pick_onnx(folder, "vector_estimator"),
        vocoder=_pick_onnx(folder, "vocoder"),
        tts_json=p("tts.json"),
        unicode_indexer=p("unicode_indexer.bin"),
        voice_style=p("voice.bin"),
    )
    provider = settings.get("tts_provider", "cpu")
    try:
        tts = s.OfflineTts(s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(
            num_threads=4, provider=provider, supertonic=st)))
    except Exception:
        if provider == "cpu":
            raise
        tts = s.OfflineTts(s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(
            num_threads=4, provider="cpu", supertonic=st)))
    return tts


def load():
    global _tts, _backend, _used
    import sherpa_onnx as s
    with _lock:
        _used = time.time()
        if _tts:
            return _tts
        st_dir = _supertonic_folder() if hasattr(s, "OfflineTtsSupertonicModelConfig") else None
        if st_dir:
            tts = _load_supertonic(s, st_dir)
            _tts, _backend = tts, "supertonic"
            return tts
        p = lambda n: os.path.join(FOLDER, n)
        first = "lexicon-gb-en.txt" if VOICES.get(VOICE, 26) >= 20 else "lexicon-us-en.txt"
        words = [p(first), *filter(os.path.exists, [p("lexicon-extra.txt")])]  # your own pronunciations, optional
        if not _known:
            for path in words:
                with open(path, encoding="utf-8") as f:
                    _known.update(line.split(" ", 1)[0].lower() for line in f)
        tts = s.OfflineTts(s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(num_threads=4,
            kokoro=s.OfflineTtsKokoroModelConfig(model=p("model.onnx"), voices=p("voices.bin"), tokens=p("tokens.txt"),
                                                 data_dir=p("espeak-ng-data"), lexicon=",".join(words)))))
        tts.generate("Hi.", sid=VOICES.get(VOICE, 26))
        _tts, _backend = tts, "kokoro"
        return tts


def rest():
    """Give the memory back after three quiet minutes."""
    global _tts, _backend
    if _tts and time.time() - _used > 180:
        _tts, _backend = None, None


def known(word):
    """The word, or something that sounds like it made of words the model can pronounce."""
    low = word.lower()
    if low in SAY_AS:
        return SAY_AS[low]
    if low in _known or not re.search("[a-z]", low):
        return word
    if low.endswith("'s") and low[:-2]:
        return known(word[:-2]) + ("s" if known(word[:-2]).lower() + "s" in _known else "")
    out, rest = [], low.replace("'", "")
    while rest:
        n = next((n for n in range(len(rest), 2, -1) if rest[:n] in _known), 0)
        out.append(rest[:n] if n else LETTERS.get(rest[0], ""))
        rest = rest[n or 1:]
    return " ".join(out)


ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
        "eighteen nineteen").split()
TENS = "x x twenty thirty forty fifty sixty seventy eighty ninety".split()


def number(n):
    """Digits are left out by the model too, so write them as words."""
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else "")
    for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            left = n % size
            return number(n // size) + " " + name + ((" and " if left < 100 else " ") + number(left) if left else "")


def digits(m):
    whole, part = m[1].replace(",", ""), m[2]
    if len(whole) > 12 or (len(whole) > 1 and whole[0] == "0"):
        out = " ".join(ONES[int(c)] for c in whole)
    elif len(whole) == 4 and whole[:2] in ("19", "20") and whole[2] != "0" and "," not in m[1]:
        out = number(int(whole[:2])) + " " + number(int(whole[2:]))  # a year
    else:
        out = number(int(whole))
    return f" {out}" + (" point " + " ".join(ONES[int(c)] for c in part) if part else "") + " "


def readable(text):
    text = re.sub(r"https?://(?:www\.)?([^\s/]+)\S*", r"\1", text).replace("’", "'")
    text = re.sub(r"\$(\d[\d,]*(?:\.\d+)?)", r"\1 dollars", text)
    for sign, word in (("%", " percent"), ("&", " and "), ("+", " plus "), ("=", " equals "), ("@", " at ")):
        text = text.replace(sign, word)
    text = re.sub(r"\b(\d{1,2}):00\b", r"\1", text)
    text = re.sub(r"\b(\d{1,2}):0(\d)\b", r"\1 oh \2", text)
    text = re.sub(r"\b(\d{1,2}):(\d\d)\b", r"\1 \2", text)
    text = re.sub(r"(\d(?:[\d,]*\d)?)(?:\.(\d+))?", digits, text)
    text = re.sub(r"[*_`#|<>\[\]{}~/\\]+", " ", text)
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    text = re.sub(r"(?<=\w)\.(?=[a-z])", " dot ", text)
    return " ".join(re.sub(r"[A-Za-z][A-Za-z']*", lambda m: known(m[0]), text).split()).replace(" .", ".").replace(" ,", ",").replace(" ?", "?")


def parts(text):
    """Sentences, so that the first one is heard while the next is still being made."""
    return [p for p in re.split(r"(?<=[.!?;:])\s+", text) if re.search(r"\w", p)]


def clean_supertonic(text):
    """Strip markdown and noisy punctuation for Supertonic-3 without Kokoro's lexicon splitting."""
    text = re.sub(r"https?://(?:www\.)?([^\s/]+)\S*", r"\1", text).replace("’", "'")
    text = re.sub(r"[*_`#|<>\[\]{}~\\]+", " ", text)
    return " ".join(text.split())


def make(text, voice=None):
    """Yields (samples, rate) for one sentence after another."""
    global _used
    import numpy as np
    import sherpa_onnx as s
    tts = load()
    if _backend == "supertonic":
        sid = _supertonic_sid(voice)
        lang = settings.get("tts_lang", "en")
        steps = int(settings.get("tts_steps", 5))
        for part in parts(clean_supertonic(text)):
            gc = s.GenerationConfig()
            gc.sid = sid
            gc.speed = SPEED
            gc.num_steps = steps
            gc.extra = {"lang": lang}
            a = tts.generate(part, gc)
            _used = time.time()
            yield np.r_[np.asarray(a.samples, "f4"), np.zeros(a.sample_rate // 8, "f4")], a.sample_rate
        return
    for part in parts(readable(text)):
        a = tts.generate(part, sid=VOICES.get(voice or VOICE, 26), speed=SPEED)
        _used = time.time()
        yield np.r_[np.asarray(a.samples, "f4"), np.zeros(a.sample_rate // 8, "f4")], a.sample_rate


def sounds(text, voice=None):
    """ElevenLabs if possible, else Kokoro."""
    global _skip_until
    if voice and voice.startswith("local:"):
        yield from make(text, voice[6:])
        return
    if key() and time.time() >= _skip_until:
        started = False
        try:
            for a in cloud(text, voice):
                started = True
                yield a
            return
        except (OSError, http.client.HTTPException, RuntimeError) as e:
            # Out of characters or a refused key won't change soon, a lost connection might.
            _skip_until = time.time() + (1800 if isinstance(e, RuntimeError) else 60)
            log(f"ElevenLabs voice failed, using Kokoro: {type(e).__name__} {e}")
            if started:  # most of it was heard already, don't start over in another voice
                return
    yield from make(text)


def say(text, stopped=lambda: False, voice=None):
    import numpy as np
    import sounddevice as sd
    ready, end = queue.Queue(), threading.Event()

    def work():
        try:
            for a in sounds(text, voice):
                ready.put(a)
                if end.is_set():
                    return
            ready.put(None)
        except Exception as e:
            ready.put(e)
    threading.Thread(target=work, daemon=True).start()
    # The sound mapper always plays on what is the default output right now, also after headphones were plugged in.
    device = next((i for i, d in enumerate(sd.query_devices())
                   if d["max_output_channels"] and "sound mapper" in d["name"].lower()), None)
    # Opening the speakers takes 0.2 s, so do it while the voice is being made. Both voices use this rate.
    out, opened = None, CLOUD_RATE
    try:
        out = sd.OutputStream(samplerate=opened, channels=1, dtype="float32", device=device)
        out.start()
        while True:
            try:
                a = ready.get(timeout=0.1)
            except queue.Empty:
                if stopped():
                    return
                continue
            if a is None:
                break
            if isinstance(a, Exception):
                raise a
            samples, rate = a
            if rate != opened:
                out.close()
                opened = rate
                out = sd.OutputStream(samplerate=rate, channels=1, dtype="float32", device=device)
                out.start()
            for i in range(0, len(samples), rate // 10):
                if stopped():
                    return out.abort()
                out.write(samples[i:i + rate // 10].reshape(-1, 1))
        out.stop()  # waits until everything was played
    finally:
        end.set()
        if out:
            out.close()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__ + "\nVoices: " + ", ".join(CLOUD) + "\nOn this PC: " + ", ".join("local:" + v for v in VOICES))
    say(sys.argv[2], voice=sys.argv[1])
