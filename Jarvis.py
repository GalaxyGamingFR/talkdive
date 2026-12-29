"""What happens after "hey Jarvis". HeyClaude.py does the listening and calls this.

"Hey Jarvis, open Discord"     opened right here, no AI involved; so are "scroll down" and the like (orders.py)
"Hey Jarvis, anything else"    done by a warm Claude session (rules: JARVIS.md, tools: tools.py)

After that no wake phrase is needed until it goes quiet: keep talking to correct it or add to it, say
"stop" to stop what it is doing, and "turn off", "bye" or "that's all" to end. Esc twice ends it at any moment.

During a voice call it never stays on, because the user is talking to friends and is muted in Discord while it
listens. It takes one request, unmutes at once, and needs "hey Jarvis" again for the next.
"""
import json, os, queue, re, subprocess, sys, threading, time, uuid
import numpy as np
import agents, api_brain, callcheck, dictate, lines, orders, overlay, pc, reel, settings, speech, system, tools

HERE = os.path.dirname(os.path.abspath(__file__))
_V3 = os.path.join(HERE, "model-parakeet-v3")
BIG = settings.path("asr_model") or (_V3 if os.path.exists(os.path.join(_V3, "tokens.txt")) else os.path.join(HERE, "model-parakeet"))
CLAUDE = settings.path("claude") or settings.path("claude", system.CLAUDE)
ACCOUNT = settings.path("claude_config_dir")  # another signed-in Claude Code account, or None for the usual one
MODEL, EFFORT = settings.get("model") or "claude-sonnet-5-6", "low"
QUICK = settings.get("quick_model") or "claude-haiku-5-5"  # answers in half the time, for requests that are simple(); it hands over what it can't do
API_MODEL = settings.get("api_model") or "claude-sonnet-4-6"
API_QUICK = settings.get("api_quick_model") or "claude-haiku-4-5"
GEMINI_MODEL = settings.get("gemini_model") or "gemini-3.6-flash"
GEMINI_QUICK = settings.get("gemini_quick_model") or "gemini-3.5-flash-lite"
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
AGENT_ALLOW = re.compile(r"^(?:(?:yes|yeah|ok|okay|please)\s+)*(?:allow|approve)(?: (?:it|that|this|them|the command|the request))?(?: please| now)?$", re.I)
AGENT_DENY = re.compile(r"^(?:(?:no|please)\s+)*(?:deny|reject|block|refuse|don'?t allow)(?: (?:it|that|this|them|the command|the request))?(?: please| now)?$", re.I)
AGENT_STATUS = re.compile(r"^(?:(?:can you |please )*(?:check |show |tell me )?(?:my )?(?:coding )?agents?(?: status)?|what are my agents doing|are any agents waiting|any agents? (?:running|waiting|done))$", re.I)
CLAUDE_USAGE = re.compile(r"^(?:(?:can you |please )*(?:check |show |what'?s |what is )?(?:my )?(?:claude|cloud|clawd|clot) (?:usage|limits?|quota)|how much (?:claude|cloud|clawd|clot) (?:usage|quota|limit) (?:do i have|is) left)$", re.I)
DICTATE = re.compile(r"^(?:(?:can you |please )*(?:dictate|write out|type out)\b[\s,:;.-]+)(.+)$", re.I)
LAST_DICTATION = re.compile(r"^(?:(?:can you |please )*(?:paste |insert |retype )?(?:my )?last dictation)$", re.I)


def local_command(words):
    """Commands handled locally in run() without calling the AI model (must never be guessed early)."""
    clean = str(words or "").strip(" .!?")
    if not clean:
        return False
    if any(p.match(clean) for p in (DICTATE, LAST_DICTATION, AGENT_STATUS, CLAUDE_USAGE)):
        return True
    st = agents.store()
    return bool(st and st.has_pending() and (AGENT_ALLOW.fullmatch(clean) or AGENT_DENY.fullmatch(clean)))


# Not for the quick model: what needs thought or taste, or does something to other people, money or files.
HARD = re.compile(r"\b(?:send\w*|messag\w*|e?-?mail\w*|text|texts|post\w*|repl(?:y|ies)|answer|respond|comment|share|publish|"
                  r"delet\w*|remov\w*|eras\w*|clear|empty|uninstall|install|buy|pay\w*|order|purchase|book|cart|checkout|"
                  r"password|account|settings?|sign|log ?in|log ?out|writ\w*|draft|rewrite|summar\w*|translat\w*|compar\w*|explain|"
                  r"why|how|should|best|better|cheap\w*|recommend|every|each|all|solve|fill|calculat\w*|figure|watch\w*|"
                  r"briefing|morning|thread|project|server|call|calendar|schedule|remind\w*|game|play\w*)\b", re.I)


ASKED = re.compile(r"\?|\b(?:yes|confirm)\b", re.I)  # "Say yes and I'll send it" is a question too
YES = re.compile(r"^\W*(?:(?:hey )?jarvis\W+)?(?:yes|yeah|yep|yup|sure|ok(?:ay)?|do it|go ahead|go for it|please do|confirm(?:ed)?|correct|"
                 r"(?:send|delete|post|buy|submit|remove) (?:it|that|them))\b(?!.*\b(?:no|not|don'?t|wait|but|instead|actually)\b)", re.I)


def simple(words):
    """Whether the quick model can be trusted with this. When in doubt it is no: a wrong click costs more than half a second."""
    return (len(words.split()) <= 14 and len(re.findall(r"\b(?:and|then|after|until|if|when|or|but)\b", words, re.I)) <= 1
            and not any(p.search(words) for p in (HARD, LONG, SCREENS)))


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
        st = agents.store()
        self.pending_request_id = st.top_request_id() if st else None  # snapshot shown prompt at speech start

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
        # People pause and restart in the middle of sentences, so leave room for that. Multi-sentence dictation waits 2 s.
        whole = self.text.rstrip().endswith((".", "?", "!"))
        enough = (2.0 if DICTATE.match(words) else 0.6 if orders.match(words) or local_command(words)
                  else 3.0 if LONG.search(words) else 2.0 if OPEN_ENDED.search(words) or not whole
                  else 0.6 if OPEN.match(words) else 1.0)
        return words if self.quiet > enough - 0.01 else None

    def likely(self):
        """The request, if this pause is probably its end. Claude can start on it while we wait to be sure."""
        if self.text is None or self.given or self.leave or not self.text.rstrip().endswith((".", "?", "!")):
            return None
        words = request(self.text)
        if len(words.split()) < 2 or any(p.search(words) for p in (NOISE, STOP, OPEN, LONG, OPEN_ENDED)) or orders.match(words) or local_command(words):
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
        if not self.early or not text or LONG.search(text) or local_command(text):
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


class Turn:
    """One request, from sending it until everything it asked for was done. That can take several answers from Claude."""

    def __init__(self, words):
        self.words, self.id = words, None         # id of the message that Claude is answering for it
        self.items, self.cutter = queue.Queue(), lines.Cutter()
        self.go, self.over = threading.Event(), threading.Event()   # it may be carried out; nothing of it runs any more
        self.dead = self.closed = False           # taken back or overtaken; Claude has nothing left to do for it
        self.ended = self.in_tool = self.acting = False
        self.said, self.done = [], []
        self.answers = self.fails = 0
        self.asked, self.first = time.time(), None
        self.yes = False                          # the user has just agreed to what Jarvis asked about


class Brain:
    """A Claude session kept running between requests, so that nothing has to start up.

    Claude writes its steps as lines (lines.py). read() takes them apart as they arrive and work() carries them out
    meanwhile, on a thread of its own. What was sent and what comes back is matched by the id of the message.
    """

    def __init__(self, log):
        self.log, self.proc, self.id = log, None, None
        self.busy = self.speaking = False
        self.off = False       # Claude understood that the session should end
        self.used = self.asked = 0.0
        self.guessed = None    # a request sent before it was certain that the user had finished, see guess()
        self.dropped = False   # a guess was taken back, which Claude has to be told
        self.quiet_since = 0.0 # when the user stopped talking, for the log
        self.turn, self.later = None, None   # the request being worked on; the rest of its sentence
        self.model, self.ids = None, set()
        self.question = 0.0    # when it last asked the user something, 0 if it said something else since
        self.reel, self.live = None, False
        self.api = None        # DirectSession (Anthropic) or GeminiSession (Google)
        self.backend = "claude_cli"
        self._controls = {}    # request_id -> (Event, [response])
        self.lock, self.state, self.hands = threading.Lock(), threading.RLock(), threading.Lock()

    def _resolve_backend(self):
        """Return (kind, api_key): ('anthropic', key), ('gemini', key), or ('claude_cli', None)."""
        mode = str(settings.get("auth_mode") or "auto").lower()
        if mode == "subscription":
            return "claude_cli", None
        if mode in ("api_key", "anthropic"):
            return "anthropic", settings.anthropic_api_key(include_environ=True)
        if mode == "gemini":
            return "gemini", settings.gemini_api_key(include_environ=True)
        # Auto mode: explicit keys in settings.json / .env take priority; else Claude CLI if present; else env keys.
        ak = settings.anthropic_api_key(include_environ=False)
        if ak:
            return "anthropic", ak
        gk = settings.gemini_api_key(include_environ=False)
        if gk:
            return "gemini", gk
        if CLAUDE and os.path.exists(CLAUDE):
            return "claude_cli", None
        ak_env = settings.anthropic_api_key(include_environ=True)
        if ak_env:
            return "anthropic", ak_env
        gk_env = settings.gemini_api_key(include_environ=True)
        if gk_env:
            return "gemini", gk_env
        return "claude_cli", None

    @property
    def held(self):
        """Claude has answered a guess, and the answer waits for confirm()."""
        return self.guessed is not None and self.turn is not None and self.turn.ended

    def warm(self):
        """Start the session if needed. Called as soon as "hey Jarvis" is heard."""
        with self.lock:
            kind, api_key = self._resolve_backend()
            self.backend = kind
            tools.native_video = (kind == "gemini")
            if kind == "anthropic" and api_key:
                if not isinstance(self.api, api_brain.DirectSession):
                    self.api = api_brain.DirectSession(
                        api_key,
                        base_url=settings.anthropic_base_url(),
                        system_prompt=settings.prompt,
                        log=self.log,
                    )
                    self.model = API_MODEL
                    self.log("hey Jarvis: using Anthropic Messages API key")
                return
            if kind == "gemini" and api_key:
                if not isinstance(self.api, api_brain.GeminiSession):
                    self.api = api_brain.GeminiSession(
                        api_key,
                        base_url=settings.gemini_base_url(),
                        system_prompt=settings.prompt,
                        log=self.log,
                    )
                    self.model = GEMINI_MODEL
                    self.log("hey Jarvis: using Google Gemini API (native video enabled)")
                return
            if self.proc and self.proc.poll() is None:
                return
            env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
            if ACCOUNT:
                env["CLAUDE_CONFIG_DIR"] = ACCOUNT
            python = sys.executable.replace("pythonw.exe", "python.exe")
            mcp = {"mcpServers": {"pc": {"command": python, "args": [TOOLS]}}}
            # Pass system prompt via file so Windows .cmd shims (npm-installed Claude Code) never truncate at newlines.
            prompt_file = os.path.join(HERE, "prompt.runtime.md")
            with open(prompt_file, "w", encoding="utf-8") as f:
                f.write(settings.prompt())
            args = [CLAUDE, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                    "--include-partial-messages", "--replay-user-messages",
                    "--model", MODEL, "--effort", EFFORT, "--setting-sources", "", "--strict-mcp-config",
                    "--mcp-config", json.dumps(mcp), "--tools", "WebSearch", "--allowedTools", "mcp__pc,WebSearch",
                    "--permission-mode", "dontAsk", "--disable-slash-commands",
                    "--system-prompt-file", prompt_file]
            if self.id and time.time() - self.used < MEMORY:
                args += ["--resume", self.id]
            self.busy, self.turn, self.later = False, None, None
            pc.save(guess=None, acting=None)
            self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         text=True, encoding="utf-8", errors="replace", bufsize=1, cwd=HERE, env=env,
                                         creationflags=pc.NO_WINDOW)
            self.model = MODEL
            self.use(QUICK)  # the first switch takes 0.7 s, so have it done before the request is there
            background(self.read, self.proc)

    def write(self, message):
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def control(self, **request):
        if self.api is not None:
            if request.get("subtype") == "interrupt":
                self.api.abort()
            return None
        rid = str(uuid.uuid4())
        self.write({"type": "control_request", "request_id": rid, "request": request})
        return rid

    def ask_control(self, timeout=8, **request):
        """Send a control_request to the warm Claude session and wait for its control_response."""
        if self.api is not None or not self.proc or self.proc.poll() is not None:
            return None
        rid = str(uuid.uuid4())
        done, box = threading.Event(), [None]
        with self.state:
            self._controls[rid] = (done, box)
        try:
            self.write({"type": "control_request", "request_id": rid, "request": request})
            done.wait(timeout)
            return box[0]
        except OSError:
            return None
        finally:
            with self.state:
                self._controls.pop(rid, None)

    def usage(self):
        """Query Claude subscription limits without spending tokens."""
        kind, api_key = self._resolve_backend()
        if kind == "anthropic" and api_key:
            return {"unavailable": "api_key_mode"}
        if kind == "gemini" and api_key:
            return {"unavailable": "gemini_mode"}
        resp = self.ask_control(timeout=8, subtype="get_usage")
        if isinstance(resp, dict):
            return agents.parse_claude_usage(resp)
        return agents.probe_claude_usage(CLAUDE, ACCOUNT)

    def _model_for(self, fast=False):
        if isinstance(self.api, api_brain.GeminiSession):
            return GEMINI_QUICK if fast else GEMINI_MODEL
        if self.api is not None:
            return API_QUICK if fast else API_MODEL
        return QUICK if fast else MODEL

    def use(self, model):
        if self.api is not None:
            self.model = model
            return
        if model != self.model:
            self.model = model
            self.control(subtype="set_model", model=model)

    def send(self, turn, content):
        turn.id, turn.ended, turn.cutter = str(uuid.uuid4()), False, lines.Cutter()
        turn.answers += 1
        self.ids.add(turn.id)
        if self.api is not None:
            background(self.api.stream_turn, turn, content, self.model)
            return
        self.write({"type": "user", "uuid": turn.id, "message": {"role": "user", "content": content}})

    # ---- requests

    def guess(self, words):
        """Send a request that is probably finished. Nothing is said or done on the PC until confirm()."""
        with self.state:
            self.guessed = words
        self.ask(words, hold=True)

    def confirm(self):
        """The user really was finished."""
        with self.state:
            self.guessed = None
            pc.save(guess=None)
            if self.turn:
                self.turn.go.set()

    def drop(self):
        """The user went on talking: take the guess back."""
        with self.state:
            if self.guessed is None:
                return
            self.guessed, turn = None, self.turn
            self.busy = self.live = False
            self.dropped = True
            pc.save(guess="no")  # tools.py refuses what it was holding back
        if turn:
            self.kill(turn)
            if not turn.ended and (self.api is not None or (self.proc and self.proc.poll() is None)):
                self.control(subtype="interrupt")

    def kill(self, turn):
        """Nothing more of this request may happen. Returns within moments, when its hands are off the mouse."""
        with self.state:
            turn.dead = True
            pc.halt.set()
        turn.go.set()
        turn.items.put(("end", None))
        turn.over.wait(1.5)
        pc.halt.clear()
        pc.save(acting=None)

    def overtake(self):
        """The user says something else while it works. Returns what Claude has to know about that."""
        turn = self.turn
        if not turn or turn.dead:
            return ""
        self.kill(turn)
        if not turn.ended and not turn.in_tool:  # in a tool, Claude Code hands the message over when the tool is done
            self.control(subtype="interrupt")
        return ("[The user says this while you were working. Steps after these did not happen: "
                + ("; ".join(turn.done[-8:]) or "none was done yet") + "]\n")

    def ask(self, words, prompt=None, hold=False, after=False):
        """after: this is the rest of the sentence that is being worked on, so let what is under way finish first."""
        self.warm()
        prompt = prompt or words
        with self.state:
            if after and self.busy and self.turn and not self.turn.dead and not self.turn.closed:
                self.later = (words, prompt)
                return
        note = self.overtake() if self.busy else ""
        if self.dropped:
            self.dropped = False
            note += "[The user had not finished. Forget the message before this one.] "
        if orders.did:
            note += f"[Already done for the user, without you: {', '.join(orders.did[-5:])}.]\n"
            orders.did.clear()
        prompt = note + prompt
        pc.save(guess="wait" if hold else None, acting=None)
        content = [{"type": "text", "text": prompt}]
        # Send the screen along, which saves Claude a round trip to look at it. Not for prompts to other agents.
        if not LONG.search(words):
            try:
                pc.looking = None
                tools.aim = pc.front()  # what Claude sees now is what its steps are meant for
                img, title = pc.capture()
                content = self.just_now() + (self.others() if SCREENS.search(words) else []) + [
                           {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": pc.jpeg(img)}},
                           {"type": "text", "text": f"[Screen now, {img.width}x{img.height}, front window: {title}]\n{prompt}"}]
            except OSError as e:  # locked screen
                self.log(f"no screenshot: {e}")
        turn = Turn(words)
        turn.yes = time.time() - self.question < 120 and bool(YES.match(words))
        with self.state:
            self.off, self.later, self.turn = False, None, turn
            self.busy, self.used, self.asked = True, time.time(), turn.asked
            if not hold:
                turn.go.set()
        self.use(self._model_for(fast=simple(words)))
        self.send(turn, content)
        background(self.work, turn)

    def others(self):
        """Pictures of the monitors that are not in use, for when the user talks about them."""
        out, mons, here = [], pc.monitors(), pc.area()
        for n, m in enumerate(mons, 1):
            if m != here:
                img = pc.shrink(pc.grab(m))[0]
                out += [{"type": "text", "text": f"[Monitor {n} of {len(mons)}, counted from the left. To click there, write "
                                                 f"> monitor {n} and > look first.]"},
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": pc.jpeg(img)}}]
        return out

    def just_now(self):
        """Recent screen movement: native MP4 / multi-frame for Gemini, or a filmstrip for Claude."""
        now = time.time()
        frames = self.reel.since(now - 8) if self.reel else []
        if reel.moves(frames) < max(4, len(frames) // 5):
            return []
        if isinstance(self.api, api_brain.GeminiSession):
            return reel.video_parts(frames, now, "[The last seconds on the screen. 0 is now.]", native_video=True)
        return [{"type": "text", "text": "[The last seconds on the screen, as a filmstrip in reading order. 0 is now.]"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": pc.jpeg(reel.strip(frames, now))}}]

    def interrupt(self):
        self.drop()
        open(pc.STOP, "w").close()  # stops the hands and the voice at once
        overlay.show("done", "Stopped")
        with self.state:
            turn, was, self.busy, self.live, self.later = self.turn, self.busy, False, False, None
            self.question = 0.0
        if was and turn and not turn.dead:
            self.kill(turn)
            if not turn.ended and (self.api is not None or (self.proc and self.proc.poll() is None)):
                self.control(subtype="interrupt")

    # ---- what Claude writes

    def read(self, proc):
        """Hands over what arrives to the request it belongs to. Never does anything slow itself."""
        current = None  # the message that is being answered
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            kind = m.get("type")
            self.id = m.get("session_id") or self.id
            if kind == "control_response":
                resp = m.get("response") or {}
                rid = resp.get("request_id") or m.get("request_id")
                with self.state:
                    waiter = self._controls.get(rid)
                if waiter:
                    waiter[1][0] = resp.get("response") if resp.get("subtype") == "success" else None
                    waiter[0].set()
                continue
            if kind == "user" and m.get("uuid") in self.ids:
                current = m["uuid"]
                continue
            turn = self.turn
            if turn is None or turn.dead or current != turn.id or m.get("parent_tool_use_id"):
                continue
            if kind == "stream_event":
                event = m["event"]
                found = []
                if event["type"] == "content_block_delta" and event["delta"]["type"] == "text_delta":
                    found = turn.cutter.feed(event["delta"]["text"])
                elif event["type"] == "content_block_stop":
                    found = turn.cutter.flush()
                for text in found:
                    if text.lstrip().startswith(">") and not turn.acting:
                        turn.acting = True
                        pc.save(acting=True)  # a tool called after these steps has to wait for them
                    turn.items.put(("line", text))
            elif kind == "assistant":
                for part in m["message"]["content"]:
                    if part["type"] == "tool_use":
                        turn.in_tool = True
                        turn.items.put(("tool", part["name"]))
            elif kind == "user":
                turn.in_tool = False
            elif kind == "result":
                turn.ended = True
                turn.items.put(("end", m))
        if self.proc is proc:
            turn, was, self.busy = self.turn, self.busy, False
            if turn and not turn.dead:
                self.kill(turn)
            if was:
                self.log("hey Jarvis failed: the Claude session ended")
                self.say("Sorry, Claude stopped working.")

    def work(self, turn):
        """Carries out one request while Claude writes it."""
        result = None
        try:
            with self.hands:  # the request before this one has let go of the mouse
                result = self.carry_out(turn)
        except Exception as e:
            self.log(f"hey Jarvis failed: {type(e).__name__} {e}")
            result = {"is_error": True, "result": str(e)}
        finally:
            turn.over.set()
        if result and not turn.dead:
            self.finish(turn, result)

    def carry_out(self, turn):
        """Returns Claude's last message when all is done, None if the request was taken back or stopped."""
        steps, skip, look = tools.Work(), False, None
        while True:
            kind, what = turn.items.get()
            turn.go.wait()
            if turn.dead or os.path.exists(pc.STOP):
                return None
            if kind == "line" and not skip:
                try:
                    step = lines.parse(what)
                except lines.Bad as e:
                    steps.fail(what.strip(), e)
                    skip = True
                    continue
                if step is None:
                    turn.said.append(what.strip())
                    if "[off]" not in what.lower() and what.strip(" ."):
                        overlay.show("working", what)
                elif step["do"] in ("look", "think"):
                    look, skip = step["do"], True  # what follows was written without having seen it
                else:
                    turn.first = turn.first or time.time()
                    skip = not steps.do(step, turn.yes)
                    if step["do"] in ("watch", "wait_change", "windows", "monitor"):
                        look = "look"  # these are only done to see something
                    if not skip:
                        turn.done.append(steps.done[-1])
            elif kind == "tool":
                turn.acting = False
                pc.save(acting=None)
                self.live = self.live or what.endswith("watch_live")
                self.talk(" ".join(turn.said))
                turn.said = []
            elif kind == "end":
                turn.acting = False
                pc.save(acting=None)
                with self.state:
                    later, self.later = self.later, None
                    if what.get("is_error") or not (later or look or steps.error):
                        turn.closed = True
                        return what
                if turn.answers >= 40:
                    return {"is_error": True, "result": "too many steps"}
                turn.fails += steps.error
                if look == "think" or turn.fails > 1 or turn.answers > 3 or later and not simple(later[0]):
                    self.use(self._model_for(fast=False))
                try:
                    content = [as_sent(c) for c in steps.report()]
                except OSError as e:  # locked screen
                    content = [{"type": "text", "text": f"no screenshot: {e}"}]
                if turn.dead:
                    return None
                note = "[Take this over: look at it afresh and do what the user asked.]" if look == "think" else "[Your steps are done.]"
                if steps.error:
                    note = "[Not all of your steps were done.]"
                self.send(turn, [*content, {"type": "text", "text": note + (f"\n{later[1]}" if later else "")}])
                turn.said, steps, skip, look = [], tools.Work(), False, None

    def finish(self, turn, m):
        """Claude is done with a request: say its answer."""
        text, failed = " ".join(turn.said), m.get("is_error")
        now = time.time()
        with self.state:
            if self.turn is not turn:
                return
            if "[off]" in text.lower():
                self.off, text = True, ""
            self.question = now if ASKED.search(text) else 0.0
            self.busy, self.used, self.live = False, now, False
        model_tag = self.model.split("-")[1] if self.model and "-" in self.model else (self.model or "claude")
        self.log(f"hey Jarvis: finished in {now - turn.asked:.1f} s, {now - self.quiet_since:.1f} s after the last word"
                 + (f", first step {turn.first - self.quiet_since:.1f} s after it" if turn.first else "")
                 + f" ({len(turn.done)} steps, {turn.answers} answers, {model_tag})")
        if failed:
            self.log("hey Jarvis failed: " + str(m.get("result"))[:300])
        if not os.path.exists(pc.STOP):
            self.say(agents.spoken_error(m.get("result"), provider=self.backend) if failed else text)

    def talk(self, text):
        """Speak in the middle of the work, only while it watches live. Watching goes on meanwhile."""
        if self.live and text.strip(" .") and not self.speaking and not os.path.exists(pc.STOP):
            self.speaking = True
            background(self.say, text)

    def say(self, text):
        if not text.strip(" ."):
            return overlay.show("done", "Done")
        overlay.show("ask" if self.question else "done", text)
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
        if self.api and not self.busy and time.time() - self.used > MEMORY:
            self.api.messages.clear()


def as_sent(part):
    """A picture as tools.py makes them, the way a message takes them."""
    if part["type"] != "image":
        return part
    return {"type": "image", "source": {"type": "base64", "media_type": part["mimeType"], "data": part["data"]}}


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
        given, done, leave, pending_id = rec.given, [d for d in rec.done if d], rec.leave, rec.pending_request_id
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
            run(words, brain, given=given, done=done, pending_request_id=pending_id)


def run(words, brain, talking=False, given="", done=(), pending_request_id=None):
    """Carry out a request, or with `talking` the first part of one. Returns what was already done, if anything."""
    if STOP.match(words):
        return brain.interrupt()
    if os.path.exists(pc.STOP):
        os.remove(pc.STOP)
    overlay.show("working", words)
    try:
        clean = words.strip(" .!?")
        if not brain.busy and not given:
            st = agents.store()
            if st and st.has_pending():
                if AGENT_ALLOW.fullmatch(clean):
                    spoken = st.decide("allow", request_id=pending_request_id, strict=(pending_request_id is not None))
                    if spoken:
                        background(brain.say, spoken)
                        return spoken
                if AGENT_DENY.fullmatch(clean):
                    spoken = st.decide("deny", request_id=pending_request_id, strict=(pending_request_id is not None))
                    if spoken:
                        background(brain.say, spoken)
                        return spoken
            if AGENT_STATUS.fullmatch(clean) and st:
                spoken = st.summary()
                background(brain.say, spoken)
                return spoken
            if CLAUDE_USAGE.fullmatch(clean):
                def _check_usage():
                    brain.say(agents.format_usage(brain.usage()))
                background(_check_usage)
                return "Claude usage"
            m_dict = DICTATE.match(clean)
            if m_dict:
                res = dictate.insert(m_dict[1])
                brain.log(f"hey Jarvis: dictated ({res['reason']})")
                orders.did.append("dictated text")
                return "Dictated" if res["inserted"] else "Copied to clipboard"
            if LAST_DICTATION.fullmatch(clean):
                last_entry = dictate.History().latest()
                if not last_entry:
                    background(brain.say, "No saved dictation yet.")
                    return "No dictation"
                res = dictate.insert(last_entry["text"])
                brain.log(f"hey Jarvis: re-pasted last dictation ({res['reason']})")
                return "Dictated" if res["inserted"] else "Copied to clipboard"
        app = OPEN.match(words) if not brain.busy and not given else None
        if app and not re.search(r"\b(?:and|then)\b", app[1], re.I):
            opened = pc.open_app(app[1])
            if opened:
                overlay.show("working" if talking else "done", "Opening " + opened)
                brain.log("hey Jarvis: opened " + opened)
                orders.did.append("opened " + opened)
                return "opened " + opened
        order = orders.match(words) if not brain.busy and not given else None
        if order and orders.do(order, brain.log):
            overlay.show("working" if talking else "done", order.shown)
            return order.shown
        if talking:
            brain.ask(words, f"[Still talking. Do this first part now, in silence:] {words}")
        elif given:
            note = f" Already done for you: {', '.join(done)}." if done else ""
            brain.ask(words, f"[Finished talking. The whole request:] {words}\n[You already got: \"{given}\".{note} "
                             "Do what is left.]", after=True)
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
