"""What happens after "hey Jarvis". HeyClaude.py does the listening and calls this.

"Hey Jarvis, open Discord"     opened right here, no AI involved
"Hey Jarvis, anything else"    done by a warm Claude session (rules: JARVIS.md, tools: tools.py)

After that no wake phrase is needed until it goes quiet: keep talking to correct it or add to it, say
"stop" to stop what it is doing, and "turn off", "bye" or "that's all" to end. Esc twice ends it at any moment.

During a voice call it never stays on, because the user is talking to friends and is muted in Discord while it
listens. It takes one request, unmutes at once, and needs "hey Jarvis" again for the next.
"""
import json, os, re, subprocess, sys, threading, time
import numpy as np
import callcheck, overlay, pc, reel, settings, speech, system

HERE = os.path.dirname(os.path.abspath(__file__))
BIG = os.path.join(HERE, "model-parakeet")  # hears unclear speech far better than small models
CLAUDE = settings.path("claude", system.CLAUDE)
ACCOUNT = settings.path("claude_config_dir")  # another signed-in Claude Code account, or None for the usual one
MODEL, EFFORT = "claude-sonnet-5-6", "low"
MEMORY = 3600          # a session this recently used is continued, so "it" and "that" still make sense
RATE = 16000
sound = system.beep

NAME = r"(?:jar[vbf]\w*|jerv\w*|javis|jarbis|jarfis|charvis|gervais|garvis|travis)\b"
HEY = r"\b(?:hey|hay|hi|yo+|yeah|you|your|you're|you'll|okay|ok|hello|hate)\b[\s,.!?-]*(?:an?\s+)?"  # "yo" often comes out as "you" or "your"
# Said alone, the name is enough: "Gil Jarvis". In the middle of a sentence it is not, or talking about it would wake it.
JARVIS = re.compile(HEY + NAME + r"|^\W*(?:\w{1,5}\W+)?jarvis\W*$", re.I)
# The wake phrase as the large model sometimes writes it: "Hey drivers", "Hey dry this", "Hey John". One word after "hey" is always it.
MISHEARD = re.compile(r"^\W*(?:hey|hay|hi|yo+)\b[\s,.!?-]*(?:(?:j(?!oin)[aeo]\w*|dri\w*|dry|dar\w+|char\w+|g[ae]r\w+)\b"
                      r"(?:\s+(?:this|is|us|his)\b)?|(?!(?:stop|cancel|quiet|bye|thanks|unmute)\b)\w+\W*$)", re.I)
BYE = re.compile(r"[\s,.!?-]*\b(?:bye|by|buy)\b[\s,.!?-]*" + NAME + r"[\s,.!?-]*$", re.I)
# Explaining a prompt takes thinking pauses, so wait longer before deciding it is finished.
LONG = re.compile(r"\b(?:prompt|tell|ask|get|have)\b.{0,40}\b(?:claude?|cloud|gemini|codex|chat ?gpt|gpt|agent)\b|\bprompt\b", re.I)
# Ways to end the session. OFF also stops the work at once; after END it finishes what it is doing.
CALLED = r"(?:jar[vbf]\w*|jerv\w*|javis|garvis|gervais|travis|claude?|clawd|cloud|clot|quad)"
LEAD = (r"^(?:(?:ok|okay|hey|yo|alright|all right|please|now|no|wait|so|and|just|uh+|um+|can you|could you|will you|would you|"
        r"i said|you can|" + CALLED + r")\s+)*")
TAIL = r"(?:\s+(?:" + CALLED + r"|now|please|for now|for me|thanks|thank you|then|already|bro|man|again))*$"
OFF = re.compile(LEAD + r"(?:(?:turn|switch|shut) (?:yourself |jarvis |the mic )?off|shut (?:yourself )?down|"
                 r"turn off (?:yourself|jarvis|the mic|your mic)|go away|go to sleep|leave me alone|un ?mute(?: me)?|"
                 r"(?:stop|quit) (?:listening|recording|talking to me)|"
                 r"(?:exit|quit|close|end|stop) (?:jarvis|the session))" + TAIL, re.I)
END = re.compile(LEAD + r"(?:that'?s (?:all|it)|(?:i'?m|we'?re) (?:done|good)|(?:good ?)?bye(?: ?bye)?|(?:by|buy)(?=\s+" + CALLED + r"|$)|see (?:you|ya)(?: later)?)" + TAIL, re.I)
THANKS = re.compile(LEAD + r"(?:thanks|thank you)(?: (?:so much|very much|a lot))?" + TAIL, re.I)
# A sentence that ends like this is not finished yet.
OPEN_ENDED = re.compile(r"(?:\b(?:and|then|to|the|an?|for|with|of|in|on|at|from|my|your|but|or|so|because|like|that|is|"
                        r"uh+|um+|also|if|when|make|called|other|just|show|show me|tell me|look at|can you|could you|"
                        r"i want|i mean|you know)|,)$", re.I)
# Where one thing to do ends and the next begins. What comes before can be started while the user is still talking.
NEXT = re.compile(r"(?:[.?!]\s+|,?\s+(?:and then|then|after that|and also|also|and)\s+(?=(?:open|go|click|type|search|find|play|"
                  r"join|close|show|make|write|put|add|turn|scroll|press|start|switch|tell|check|look|send|pick|set|take)\b)|"
                  r",?\s+(?:and then|after that)\s+)(?=\S+\s+\S+)", re.I)
SCREENS = re.compile(r"\b(?:monitors?|screens|displays?|(?:other|second|left|right) (?:screen|one|side))\b", re.I)
# What the speech model makes up from noise.
NOISE = re.compile(r"^(?:you|the|uh+|um+|hmm+|mm+|oh|ah|so|and|okay|ok|i|a)?$", re.I)
STOP = re.compile(r"^(?:stop|cancel|k[ea]ns[ea]l(?: k\w*)?|never ?mind|shut up|be quiet|quiet|wait stop)(?: it| that| now| please)?$", re.I)
OPEN = re.compile(r"^(?:can you |could you |please )*(?:open|launch|start)(?: up)? (.+?)(?: for me| please| now)*$", re.I)


def leaving(text):
    """"off" or "end" if that is all these words say, else None. "Turn off the lights" and "that's it, now..." are requests."""
    bits = [" ".join(re.sub(r"[^\w\s']", " ", b).split()) for b in re.split(r"[.?!,;]+", text.replace("\u2019", "'"))]
    bits = [b for b in bits if not NOISE.match(b) and not re.fullmatch(CALLED + "|bro|man", b, re.I) and not re.fullmatch(HEY + NAME, b, re.I)]
    if not bits or not all(OFF.match(b) or END.match(b) or THANKS.match(b) for b in bits):
        return None
    return "off" if any(OFF.match(b) for b in bits) else "end"


class Ears:
    """The larger speech model, loaded only while it is needed because memory is tight."""

    def __init__(self, load):
        self.load, self.asr, self.used, self.lock = load, None, 0, threading.Lock()

    def hear(self, audio):
        self.used = time.time()
        with self.lock:
            self.asr = self.asr or self.load(BIG)
            return " ".join(t for t in map(self._one, pieces(audio)) if t)

    def warm(self):
        with self.lock:
            self.used = time.time()
            self.asr = self.asr or self.load(BIG)

    def glance(self, x):
        """One quick look at a short clip, for the wake phrase."""
        with self.lock:
            self.used = time.time()
            self.asr = self.asr or self.load(BIG)
            return self._decode(x)

    def _one(self, x):
        if len(x) > 3 * RATE:
            return self._decode(x)
        # Silence around a short word ("stop") makes the model return nothing, so trim it off.
        text = self._decode(trim(x, 0.3)) or self._decode(trim(x, 0.1))
        return re.sub(r"^(\w+)(?:[\s,.!]+\1\b)+[.!]*$", r"\1", text, flags=re.I)  # it may stutter: "stop stop stop"

    def _decode(self, x):
        s = self.asr.create_stream()
        s.accept_waveform(RATE, x * min(300.0, 0.5 / max(1e-4, float(np.abs(x).max()))))
        self.asr.decode_stream(s)
        return s.result.text.strip()

    def rest(self):
        if self.asr and time.time() - self.used > 180:
            self.asr = None


def trim(x, room):
    """Cut the quiet ends off, leaving `room` seconds on both sides."""
    step = RATE // 50
    loud = np.array([np.abs(x[i:i + step]).mean() for i in range(0, max(1, len(x) - step), step)])
    hits = np.flatnonzero(loud > 0.12 * loud.max())
    return x[max(0, int(hits[0] * step - room * RATE)):int((hits[-1] + 1) * step + room * RATE)]


def pieces(audio, longest=15):
    """Split at the quietest moment of each 8-15 s stretch: the model is unreliable on long audio."""
    step = RATE // 10
    while len(audio) > longest * RATE:
        zone = audio[8 * RATE:longest * RATE]
        loud = [float(np.abs(zone[i:i + step]).mean()) for i in range(0, len(zone) - step, step)]
        cut = 8 * RATE + int(np.argmin(loud)) * step + step // 2
        yield audio[:cut]
        audio = audio[cut:]
    if len(audio) > RATE // 4:
        yield audio


def request(text):
    """The words after the last "hey Jarvis", without a closing "bye Jarvis"."""
    hits = list(JARVIS.finditer(text))
    return BYE.sub("", text[hits[-1].end():] if hits else MISHEARD.sub("", text)).strip(" ,.!?-")


class Recording:
    """Collects one spoken request. feed() returns the text when it is finished, else None."""

    def __init__(self, ears, start, noise, patience=6):
        self.ears, self.audio, self.patience = ears, [start], patience
        self.floor = max(0.0003, 2.5 * noise)
        self.peak = max(float(np.sqrt(np.mean(h ** 2))) for h in np.array_split(start, 5))
        self.quiet = 0.0
        self.tries = 0
        self.early, self.given, self.done = True, "", []   # what was already acted on while still talking
        self.partial, self.stable, self.reading, self.read_at = "", "", False, 0.0
        self.text = None       # transcript of everything so far, or None after new speech
        self.longest = 180     # seconds; less during a call, where the talking may never pause
        self.leave = None      # how these words end the session, see leaving()

    def feed(self, block):
        self.audio.append(block)
        level = float(np.sqrt(np.mean(block ** 2)))
        self.peak = max(self.peak * 0.98 ** (len(block) / (0.4 * RATE)), level)
        length = sum(map(len, self.audio)) / RATE
        if level > max(self.floor, 0.15 * self.peak):
            self.quiet, self.text, self.tries = 0.0, None, 0
        else:
            self.quiet += len(block) / RATE
        if length > self.longest:
            return request(self.ears.hear(np.concatenate(self.audio)))
        if self.quiet == 0:
            self.read_ahead(length)
        # Recognise during the first short pause, so the words are ready when the pause turns out to be the end.
        if self.quiet < 0.25:
            return None
        if self.text is None or (not request(self.text) and self.tries < 3 and self.quiet > 0.25 + 0.3 * self.tries):
            self.tries += 1
            self.text = self.ears.hear(np.concatenate(self.audio))
            if request(self.text):
                overlay.show("listening", request(self.text))
        words = request(self.text)
        # request() cuts a closing "bye Jarvis" off, so look at the full text too.
        self.leave = leaving(words) or leaving(self.text)
        if self.leave:
            return (words or self.text) if self.quiet > 0.59 else None
        if BYE.search(self.text):
            self.leave = "end"  # a request with a goodbye after it
        if not words:
            return "" if self.quiet > self.patience else None
        if BYE.search(self.text) or STOP.match(words):
            return words
        # People pause and restart in the middle of sentences, so leave room for that. Opening an app is safe at once.
        whole = self.text.rstrip().endswith((".", "?", "!"))
        enough = (3.0 if LONG.search(words) else 2.0 if OPEN_ENDED.search(words) or not whole
                  else 0.6 if OPEN.match(words) else 1.0)
        return words if self.quiet > enough - 0.01 else None

    def likely(self):
        """The request, if this pause is probably its end. Claude can start on it while we wait to be sure."""
        if self.text is None or self.given or self.leave or not self.text.rstrip().endswith((".", "?", "!")):
            return None
        words = request(self.text)
        if len(words.split()) < 2 or any(p.search(words) for p in (NOISE, STOP, OPEN, LONG, OPEN_ENDED)):
            return None
        return words

    def read_ahead(self, length):
        """Recognise what was said so far, in the background, while the user goes on talking."""
        if self.reading or length < 1.5 or length > 14 or time.time() - self.read_at < 0.6 or not self.ears.asr:
            return
        self.reading, self.read_at = True, time.time()
        audio = np.concatenate(self.audio)

        def go():
            try:
                words = request(self.ears.hear(audio))
                if words:
                    self.stable, self.partial = self.partial, words
                    overlay.show("listening", words)
            finally:
                self.reading = False
        threading.Thread(target=go, daemon=True).start()

    def ready_part(self):
        """The next finished part of an unfinished sentence, heard the same way twice, or None."""
        text = self.partial
        if not self.early or not text or LONG.search(text):
            return None
        breaks = list(NEXT.finditer(text))
        part = text[:breaks[-1].start()].strip(" ,.!?") if breaks else ""
        if len(part.split()) < 2 or not same_start(self.stable, part) or same_start(self.given, part) or leaving(part):
            return None
        if not same_start(part, self.given):  # it now hears the beginning differently: leave the rest to the end
            self.early = False
            return None
        new = " ".join(part.split()[len(self.given.split()):])
        self.given = part
        return re.sub(r"^(?:and then|then|after that|and also|also|and)\s+", "", new.strip(" ,.!?"), flags=re.I)


def same_start(text, start):
    """Whether text begins with the words of start, ignoring case and punctuation."""
    a, b = (re.sub(r"[^\w\s]", "", t.lower()).split() for t in (text, start))
    return a[:len(b)] == b


def same(a, b):
    return same_start(a, b) and same_start(b, a)


TOOLS = os.path.join(HERE, "tools.py")


class Brain:
    """A Claude session kept running between requests, so that nothing has to start up.

    A message sent while it works steers it: Claude Code hands it over between two steps.
    """

    def __init__(self, log):
        self.log, self.proc, self.id = log, None, None
        self.busy = self.speaking = False
        self.off = False       # Claude understood that the session should end
        self.used = self.asked = 0.0
        self.guessed = None    # a request sent before it was certain that the user had finished, see guess()
        self.held = None       # Claude's answer to it, if that came first
        self.dropped = False   # a guess was taken back, which Claude has to be told
        self.ignore = 0.0      # until then, what Claude sends belongs to a guess that was taken back
        self.quiet_since = 0.0 # when the user stopped talking, for the log
        self.turn = threading.RLock()
        self.reel, self.live = None, False
        self.lock = threading.Lock()

    def warm(self):
        """Start the session if needed. Called as soon as "hey Jarvis" is heard."""
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return
            env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
            if ACCOUNT:
                env["CLAUDE_CONFIG_DIR"] = ACCOUNT
            python = sys.executable.replace("pythonw.exe", "python.exe")
            mcp = {"mcpServers": {"pc": {"command": python, "args": [TOOLS]}}}
            args = [CLAUDE, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                    "--model", MODEL, "--effort", EFFORT, "--setting-sources", "", "--strict-mcp-config",
                    "--mcp-config", json.dumps(mcp), "--tools", "WebSearch", "--allowedTools", "mcp__pc,WebSearch",
                    "--permission-mode", "dontAsk", "--disable-slash-commands",
                    "--system-prompt", settings.prompt()]
            if self.id and time.time() - self.used < MEMORY:
                args += ["--resume", self.id]
            self.busy = False
            self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         text=True, encoding="utf-8", errors="replace", bufsize=1, cwd=HERE, env=env,
                                         creationflags=pc.NO_WINDOW)
            background(self.read, self.proc)

    def write(self, message):
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def guess(self, words):
        """Send a request that is probably finished. Nothing is said or done on the PC until confirm()."""
        with self.turn:
            self.guessed, self.held = words, None
        self.ask(words, hold="wait")

    def confirm(self):
        """The user really was finished."""
        with self.turn:
            held, self.guessed, self.held = self.held, None, None
            pc.save(guess=None)
        if held:
            background(self.finish, held)

    def drop(self):
        """The user went on talking: take the guess back."""
        with self.turn:
            if self.guessed is None:
                return
            answered, self.guessed, self.held = self.held, None, None
            self.busy = self.live = False
            self.dropped = True
            pc.save(guess="no")  # tools.py refuses what it was holding back
            if not answered and self.proc and self.proc.poll() is None:
                self.ignore = time.time() + 3
                self.write({"type": "control_request", "request_id": f"drop{time.time()}", "request": {"subtype": "interrupt"}})

    def ask(self, words, prompt=None, hold=None):
        self.warm()
        prompt = prompt or words
        if self.dropped:
            self.dropped = False
            prompt = "[The user had not finished. Forget the message before this one.] " + prompt
        pc.save(guess=hold)
        content = [{"type": "text", "text": prompt}]
        # Send the screen along, which saves Claude a round trip to look at it. Not while it works (it is looking
        # already), nor for prompts to other agents (they don't need it).
        if not self.busy and not LONG.search(words):
            try:
                target = pc.front()
                img, title = pc.capture()
                pc.save(aim=target)
                content = self.just_now() + (self.others() if SCREENS.search(words) else []) + [
                           {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": pc.jpeg(img)}},
                           {"type": "text", "text": f"[Screen now, {img.width}x{img.height}, front window: {title}]\n{prompt}"}]
            except OSError as e:  # locked screen
                self.log(f"no screenshot: {e}")
        self.off = False
        self.busy, self.used, self.asked = True, time.time(), time.time()
        self.write({"type": "user", "message": {"role": "user", "content": content}})

    def others(self):
        """Pictures of the monitors that are not in use, for when the user talks about them."""
        out, mons, here = [], pc.monitors(), pc.area()
        for n, m in enumerate(mons, 1):
            if m != here:
                img = pc.shrink(pc.grab(m))[0]
                out += [{"type": "text", "text": f"[Monitor {n} of {len(mons)}, counted from the left. To click there, use the step "
                                                 f"monitor {n} first.]"},
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": pc.jpeg(img)}}]
        return out

    def just_now(self):
        """A filmstrip of the last seconds if the screen was moving, so that "what just happened?" can be answered."""
        now = time.time()
        frames = self.reel.since(now - 8) if self.reel else []
        if reel.moves(frames) < max(4, len(frames) // 5):
            return []
        return [{"type": "text", "text": "[The last seconds on the screen, as a filmstrip in reading order. 0 is now.]"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": pc.jpeg(reel.strip(frames, now))}}]

    def interrupt(self):
        self.drop()
        open(pc.STOP, "w").close()  # stops the hands and the voice at once
        overlay.show("done", "Stopped")
        if self.busy and self.proc.poll() is None:
            self.write({"type": "control_request", "request_id": f"stop{time.time()}", "request": {"subtype": "interrupt"}})

    def read(self, proc):
        text = ""  # what it said last, spoken only once it is clear that more follows
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            kind = m.get("type")
            self.id = m.get("session_id") or self.id
            if kind in ("assistant", "result") and time.time() < self.ignore:
                if kind == "result":  # the end of a guess that was taken back
                    self.ignore = 0.0
                continue
            if kind == "assistant":
                self.busy = True
                for part in m["message"]["content"]:
                    if part["type"] == "tool_use":
                        self.live = self.live or part["name"].endswith("watch_live")
                        self.talk(text)
                        text = ""
                    if part["type"] == "text" and part["text"].strip(" .") and "[off]" not in part["text"].lower():
                        if self.guessed is None:
                            overlay.show("working", part["text"])
                        text = part["text"]
            elif kind == "result":
                text = ""
                with self.turn:
                    if self.guessed is not None:  # keep it until it is certain that the user had finished
                        self.held = m
                        continue
                self.finish(m)
        if self.proc is proc:
            if self.busy:
                self.log("hey Jarvis failed: the Claude session ended")
                self.say("Sorry, Claude stopped working.")
            self.busy = False

    def finish(self, m):
        """Claude is done with a request: say its answer."""
        if "[off]" in str(m.get("result")).lower():
            self.off, m["result"] = True, ""
        self.busy, self.used, self.live = False, time.time(), False
        self.log(f"hey Jarvis: finished in {time.time() - self.asked:.1f} s, {time.time() - self.quiet_since:.1f} s after the "
                 f"last word ({m.get('subtype')}, {m.get('num_turns')} turns)")
        if not os.path.exists(pc.STOP):
            failed = m.get("is_error")
            if failed:
                self.log("hey Jarvis failed: " + str(m.get("result"))[:300])
            self.say("Sorry, that didn't work." if failed else m.get("result") or "")

    def talk(self, text):
        """Speak in the middle of the work, only while it watches live. Watching goes on meanwhile."""
        if self.live and self.guessed is None and text.strip(" .") and not self.speaking and not os.path.exists(pc.STOP):
            self.speaking = True
            background(self.say, text)

    def say(self, text):
        if not text.strip(" ."):
            return overlay.show("done", "Done")
        overlay.show("done", text)
        self.speaking = True
        try:
            pc.say(text)
        except Exception as e:
            self.log(f"could not speak: {type(e).__name__} {e}")
        finally:
            self.speaking, self.used = False, time.time()

    def rest(self):
        """End the process after ten idle minutes to give its memory back."""
        if self.proc and not self.busy and time.time() - self.used > 600:
            self.proc.stdin.close()
            self.proc = None


def loudness(block):
    return float(np.sqrt(np.mean(block ** 2)))


def converse(ears, brain, det, hops, wants_dictation, mute=lambda on: None, call=None):
    """One live session on one microphone. Returns "hey" if it ended with "hey Claude", else None.

    hops() gives the next 0.1 s of audio. Listening goes on while Claude works, and for 8 s after.
    mute(True) mutes the user in Discord, mute(False) undoes it. call.on tells whether there is a voice call.
    """
    call = call or callcheck.Watch(brain.log)
    overlay.ended.clear()
    if os.path.exists(pc.STOP):  # left over from the last session
        os.remove(pc.STOP)
    brain.off = False
    mute(True)
    noise = min(det.levels)
    sound()
    overlay.show("listening", "Listening...")
    background(brain.warm)
    background(pc.start_apps)
    background(ears.warm)
    background(speech.warm)
    brain.reel = reel.Reel(10, 6)
    overlay.set_session(True)
    try:
        return listen(ears, brain, det, hops, wants_dictation, noise, mute, call)
    finally:
        brain.drop()
        overlay.set_session(False)
        mute(False)
        call.stop()
        brain.reel.stop()


def listen(ears, brain, det, hops, wants_dictation, noise, mute, call):
    rec, first, before, last = Recording(ears, det.audio, noise), True, [], time.time()
    det.clear()  # or it would hear the same "hey Jarvis" again when it goes back to waiting for one
    closing, waiting = False, []  # closing: only finish the work, then end
    guesses = 0
    while True:
        hop = hops()
        brain.reel.touch()
        if overlay.ended.is_set():  # Esc twice
            brain.interrupt()
            brain.log("hey Jarvis: ended with Esc")
            return None
        if brain.off and not brain.busy:
            brain.log("hey Jarvis: turned off by Claude")
            return overlay.show("done", "Off")
        if rec and call.on:
            rec.longest = 30
        elif rec is None and (call.on or closing):
            # The user is talking to friends now. Unmute them, and listen for nothing but the wake phrase.
            mute(False)
            if not brain.busy and not brain.speaking:
                return None
            last = time.time()
            waiting.append(hop)
            if brain.speaking:
                waiting = []
                det.clear()
            elif sum(map(len, waiting)) >= 0.4 * RATE:
                said, waiting = det.feed(np.concatenate(waiting), False), []
                if said == "hey":
                    return "hey"
                if said == "jarvis":
                    mute(True)
                    sound()
                    overlay.show("listening", "Listening...")
                    rec, closing = Recording(ears, det.audio, noise), False
                    det.clear()
            continue
        mute(True)  # still, or again if the call just ended
        if brain.speaking:  # don't listen to its own voice
            rec, before, last = None, [], time.time()
            continue
        if rec is None:
            if loudness(hop) > max(0.0006, 3 * noise):
                rec = Recording(ears, np.concatenate([*before, hop]), noise, 2)
            elif brain.busy:
                last = time.time()
            elif time.time() - last > 8:
                return overlay.show("done", "")
            before = [*before, hop][-5:]
            continue
        words = rec.feed(hop)
        if words is None:
            part = rec.ready_part()
            if part:
                brain.drop()
                first = False
                brain.log("hey Jarvis: started on a part while still listening")
                rec.done.append(run(part, brain, talking=True))
                continue
            likely = rec.likely()
            if likely and brain.guessed is not None and not same(likely, brain.guessed):
                brain.drop()  # there was more to come
            if likely and brain.guessed is None and not brain.busy and guesses < 2:
                guesses += 1
                if os.path.exists(pc.STOP):
                    os.remove(pc.STOP)
                try:
                    brain.guess(likely)
                except Exception as e:  # then it is simply asked at the end
                    brain.log(f"could not start early: {type(e).__name__} {e}")
                    brain.drop()
            continue
        given, done, leave = rec.given, [d for d in rec.done if d], rec.leave
        brain.quiet_since = time.time() - rec.quiet
        right = brain.guessed is not None and not leave and same(words, brain.guessed)
        if not right:
            brain.drop()
        rec, before, guesses = None, [], 0
        if leave and leaving(words):
            brain.log(f"hey Jarvis: told to end ({leave})")
            if leave == "off" or not brain.busy:
                if brain.busy:
                    brain.interrupt()
                return overlay.show("done", "Off")
            closing = True  # it says bye while the work goes on
            continue
        if NOISE.match(words):
            if first:
                return overlay.show("done", "Didn't hear a request")
            continue
        first, last = False, time.time()
        if wants_dictation(words):
            return "hey"
        if STOP.match(words) and not brain.busy:  # nothing to stop but the session itself
            return overlay.show("done", "Off")
        closing = bool(leave)
        brain.log("hey Jarvis: heard a request" + (", already started" if right else " while working" if brain.busy else ""))
        if right:
            overlay.show("working", words)
            brain.confirm()
        else:
            run(words, brain, given=given, done=done)


def run(words, brain, talking=False, given="", done=()):
    """Carry out a request, or with `talking` the first part of one. Returns what was already done, if anything."""
    if STOP.match(words):
        return brain.interrupt()
    if os.path.exists(pc.STOP):
        os.remove(pc.STOP)
    overlay.show("working", words)
    try:
        app = OPEN.match(words) if not brain.busy and not given else None
        if app and not re.search(r"\b(?:and|then)\b", app[1], re.I):
            opened = pc.open_app(app[1])
            if opened:
                overlay.show("working" if talking else "done", "Opening " + opened)
                brain.log("hey Jarvis: opened " + opened)
                return "opened " + opened
        if talking:
            brain.ask(words, f"[Still talking. Do this first part now, in silence:] {words}")
        elif given:
            note = f" Already done for you: {', '.join(done)}." if done else ""
            brain.ask(words, f"[Finished talking. The whole request:] {words}\n[You already got: \"{given}\".{note} "
                             "Do what is left.]")
        else:
            brain.ask(words)
    except Exception as e:
        brain.log(f"hey Jarvis failed: {type(e).__name__} {e}")
        overlay.show("done", "That didn't work: " + type(e).__name__)


def background(fn, *args):
    def go():
        system.start_thread()
        fn(*args)
    threading.Thread(target=go, daemon=True).start()
