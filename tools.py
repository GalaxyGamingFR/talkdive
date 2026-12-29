"""The only things the Jarvis session can do.

Jarvis.py runs the steps on the PC (class Work) as Claude writes them, see lines.py. The rest is served to Claude over
MCP (newline-delimited JSON-RPC on stdio).
"""
import json, os, re, sqlite3, subprocess, sys, time
import math
import eyes, overlay, pc, reel, settings

STATE_DB = os.path.expanduser("~/.t3/userdata/statev2.sqlite")
AGENTS = {  # provider, model
    "claude": ("claudeAgent", "claude-opus-5-6"),
    "gemini": ("antigravity", "gemini-4-neon"),
    "codex": ("codex", "gpt-6-luna"),
    **settings.get("agents", {}),
}
WEB = re.compile(r"^https?://", re.I)

TOOLS = [
    {"name": "watch_live",
     "description": "Live video of the screen, only for when the user asks you to watch or follow something. To see "
                    "the screen once, write > look instead. Returns a filmstrip of everything since your last call, with no gaps: "
                    "what happened while you were thinking or talking is in it too. Waits while nothing moves. Call it "
                    "again and again to keep watching. Times count from when you started.",
     "inputSchema": {"type": "object", "properties": {"seconds": {
         "type": "number", "description": "How much new video to wait for, default 2. Less reacts faster, 0.5 to 15"},
         "monitor": {"type": "integer", "description": "Which monitor, 1 is the leftmost. Default: the one in use"}}}},
    {"name": "draw",
     "description": "Draw on top of the user's screen: tag things, circle them, point, or show an answer as text. "
                    "Replaces the previous drawing; an empty list clears it. Coordinates are screenshot pixels. "
                    "ring and box go around x y, or from x y to to_x to_y; arrow points from x y at to_x to_y; label is "
                    "words on a coloured background centred on x y. size is the text height (default 19).",
     "inputSchema": {"type": "object", "required": ["items"], "properties": {
         "seconds": {"type": "number", "description": "How long it stays, default 12, max 900"},
         "items": {"type": "array", "items": {"type": "object", "required": ["kind"], "properties": {
             "kind": {"enum": ["label", "ring", "box", "arrow"]}, "x": {"type": "number"}, "y": {"type": "number"},
             "to_x": {"type": "number"}, "to_y": {"type": "number"}, "text": {"type": "string"},
             "color": {"type": "string"}, "size": {"type": "number"}}}}}}},
    {"name": "briefing", "description": "The user's own report: what got done, numbers, what needs them, today's plans. "
     "Use it for \"what's my morning\", \"what did we get done\", \"what do I have today\", \"what needs me\".",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "projects", "description": "List the T3 Code projects a coding agent can work in.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "prompt_agent",
     "description": "Give a coding agent a job: starts a new T3 Code thread. It works on its own; don't wait for it.",
     "inputSchema": {"type": "object", "required": ["agent", "project", "title", "message"], "properties": {
         "agent": {"enum": list(AGENTS)}, "project": {"type": "string", "description": "Project name"},
         "title": {"type": "string"}, "message": {"type": "string"}}}},
    {"name": "threads", "description": "List a project's latest threads and their status.",
     "inputSchema": {"type": "object", "required": ["project"], "properties": {"project": {"type": "string"}}}},
    {"name": "message_thread", "description": "Send a follow-up to an existing thread.",
     "inputSchema": {"type": "object", "required": ["thread_id", "message"], "properties": {
         "thread_id": {"type": "string"}, "message": {"type": "string"}}}},
    {"name": "read_thread", "description": "Read a thread's state and latest messages.",
     "inputSchema": {"type": "object", "required": ["thread_id"], "properties": {"thread_id": {"type": "string"}}}},
]


# Typing here would mean prompting the wrong thread, or running commands from misheard words.
NO_TYPING = ("t3 code", "windowsterminal", "powershell", "pwsh", "cmd.exe", "conhost", "openconsole", "wezterm",
             "alacritty", "terminal", "iterm", "ghostty", "kitty", "warp", "hyper")
# Games with anti-cheat: input from a program can get the account banned, so never send any there.
NO_INPUT = ("valorant", "riot", "league of legends", "fortnite", "cs2", "r5apex", "robloxplayer", "easyanticheat",
            "rainbowsix", "eldenring", "cod.exe", "cod2", "codmw", "overwatch", "pubg", "tslgame", "faceit", "escapefromtarkov", "destiny2")
aim = None  # (window, process) that the next click or key is meant for


def check_aim():
    """The user can switch windows at any moment: never let input land in a window it was not meant for."""
    window, process = pc.front()
    if aim is None or process != aim[1]:
        raise ValueError(f"the window in front is now {pc.title(window)!r}, not the one you were using. Nothing more "
                         "was sent. If the user switched to it, leave them alone: say so and end your turn.")


def check_game():
    name = pc.process_name(pc.front()[1]).lower()
    if name.startswith(NO_INPUT):
        raise ValueError(f"{name} has anti-cheat: controlling the PC while it is in front could get the user banned. "
                         "Nothing was sent. Say so and end your turn.")


def check_typing(keys=""):
    check_aim()
    window, process = pc.front()
    if pc.process_name(process).startswith(NO_TYPING) or pc.title(window) == "Run" or keys in ("win+r", "win+x"):
        raise ValueError("typing into T3 Code, terminals and the Run box is blocked. For T3 Code threads use "
                         "prompt_agent or message_thread.")


# Buttons that reach other people, cost money or can't be undone. Claude is told to ask first; this makes sure of it.
ASK = re.compile(r"\b(?:send|post|publish|tweet|submit|delete|erase|remove|empty|discard|uninstall|buy|pay|purchase|checkout|check out|"
                 r"(?:place|order)(?: \w+)? (?:order|now)|subscribe|unsubscribe|transfer|donate|deploy|merge)\b", re.I)


def under(x, y):
    """The words of the button at this place on the screen, or nothing."""
    on = next((m for m in pc.monitors() if m[0] <= x < m[2] and m[1] <= y < m[3]), None)
    if not on:
        return ""
    left, top, right, bottom = on
    box = (max(left, x - 220), max(top, y - 45), min(right, x + 220), min(bottom, y + 45))
    for row in eyes.words(pc.grab(box)):
        if len(row) <= 4 and row[0][1] - 25 <= x - box[0] <= row[-1][3] + 25 and row[0][2] - 14 <= y - box[1] <= row[0][4] + 14:
            return " ".join(w[0] for w in row)
    return ""


def check_asked(s):
    """Refuse a click on such a button. Only for steps the user has not just said yes to."""
    if s["do"] == "click_text":
        words = s["text"]
    elif s["do"] in ("click", "double_click"):
        shot = pc.state()["shot"]
        words = under(round(shot["left"] + s["x"] * shot["scale"]), round(shot["top"] + s["y"] * shot["scale"]))
    else:
        return
    if ASK.search(words):
        raise ValueError(f"that is {words!r}, which needs the user's yes first. Say what it will do, ask, and end your turn.")


def look_at(n):
    mons = pc.monitors()
    if not 1 <= n <= len(mons):
        raise ValueError(f"there are {len(mons)} monitors, counted from the left")
    pc.looking = mons[n - 1]
    pc.capture()


def wait_for_new_front(before, seconds=6, app=""):
    """After opening something: aim at the window that comes up."""
    global aim
    end = time.time() + seconds
    while time.time() < end and not pc.stopped():
        window, process = pc.front()
        there = pc.is_app(process, app) if app else None
        if there or there is None and window not in (before[0], 0) and pc.title(window):
            time.sleep(0.4)
            aim = pc.front()
            return
        time.sleep(0.1)
    aim = None


def locate(s, seconds):
    """Look for words on the screen, about five times a second, until they are there. Returns physical x, y."""
    end, lines, last = time.time() + seconds, [], None
    while True:
        if pc.stopped():
            raise ValueError("stopped by the user")
        img, left, top = pc.screen()
        now = img.reduce(8).convert("L").tobytes()
        if now != last:  # reading is the slow part, so only read when something moved
            lines, last = eyes.words(img), now
            hits = eyes.find(lines, s["text"])
            spots = [((b[0] + b[2]) / 2 + left, (b[1] + b[3]) / 2 + top) for b in hits]
            if len(spots) > 1 and "x" in s:
                shot = pc.state()["shot"]
                x, y = shot["left"] + s["x"] * shot["scale"], shot["top"] + s["y"] * shot["scale"]
                spots = [min(spots, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)]
            if len(spots) == 1 or (spots and s["do"] == "wait_text"):
                return round(spots[0][0]), round(spots[0][1])
            if spots:
                raise ValueError(f"{s['text']!r} is on the screen {len(spots)} times: give x and y of the one you mean")
        if time.time() > end:
            raise ValueError(f"{s['text']!r} did not appear within {seconds:g} s")
        time.sleep(0.05)


def wait_change(s):
    """Watch an area cheaply (about 15 times a second) and return frames from the moment it changes."""
    end, shot = time.time() + min(60, float(s.get("amount", 30))), pc.state()["shot"]
    left, top, (w, h) = shot["left"], shot["top"], shot["size"]
    def look():
        g = pc.glance((left, top, left + w, top + h))
        if "to_x" not in s:
            return g
        k = shot["scale"] / 8
        a, b = sorted((s["x"], s["to_x"])), sorted((s["y"], s["to_y"]))
        cut = lambda lo, hi: slice(math.ceil(lo * k), max(math.ceil(lo * k) + 1, int(hi * k)))  # nothing from outside
        return g[cut(*b), cut(*a)]
    first = look()
    while time.time() < end and not pc.stopped():
        time.sleep(0.03)
        if pc.changed(first, look()) > 0.02:
            return watch(0.8)
    raise ValueError("nothing changed there")


def step(s):
    global aim
    do = s["do"]
    if do == "see":
        return None
    if do == "monitor":
        look_at(int(s["amount"]))
        return None
    if do == "windows":
        return "; ".join(t for _, t in pc.windows())
    if do == "wait_text":
        locate(s, min(60, float(s.get("amount", 10))))
        return f"{s['text']!r} appeared"
    if do == "wait_still":
        return pc.settle(min(15, float(s.get("amount", 5))), 0.7)
    if do == "wait":
        end = time.time() + min(15, float(s.get("amount", 1)))
        while time.time() < end and not pc.stopped():
            time.sleep(0.1)
        return None
    check_game()
    pc.check_allowed()
    before = pc.front()
    if do in ("click", "double_click", "right_click", "drag", "scroll", "click_text"):
        check_aim()
    elif do in ("type", "key"):
        check_typing(s["text"].lower().replace(" ", "") if do == "key" else "")
    try:
        if do in ("click", "double_click", "right_click"):
            pc.click(s["x"], s["y"], {"double_click": "double", "right_click": "right"}.get(do, "left"))
        elif do == "click_text":
            x, y = locate(s, min(60, float(s.get("amount", 5))))
            check_game()
            pc.check_allowed()
            check_aim()
            pc.glide(x, y)
            pc.press_mouse()
        elif do == "drag":
            pc.move(s["x"], s["y"])
            down, up = pc.click_events("left")
            pc.send(*down)
            time.sleep(0.08)
            pc.move(s["to_x"], s["to_y"])
            time.sleep(0.08)
            pc.send(*up)
        elif do == "scroll":
            pc.scroll(s["x"], s["y"], s.get("amount", -3))
        elif do == "type":
            pc.type_text(s["text"], check_typing)
        elif do == "key":
            pc.key(s["text"])
        elif do == "open":
            pc.looking = None
            if WEB.match(s["text"]):
                pc.open_link(s["text"])
                wait_for_new_front(before, 4)
                return "opened " + s["text"]
            name = pc.open_app(s["text"])
            if not name:
                raise ValueError(f"no app called {s['text']!r}")
            wait_for_new_front(before, app=name)
            return "opened " + name + ("" if aim else ", but no new window came up yet: look first")
        elif do == "focus":
            if not pc.focus(s["text"]):
                raise ValueError(f"no window titled {s['text']!r}. Open: " + "; ".join(t for _, t in pc.windows()))
            aim, pc.looking = pc.front(), None
    finally:
        pc.done()
    if do in ("click", "double_click", "right_click", "drag", "key", "click_text"):
        time.sleep(0.15)  # what we just did may bring up another window; that one is ours too
        aim = pc.front()


def describe(s):
    detail = s.get("text") or (f"{s['amount']:g}" if "amount" in s else "")
    return (s["do"].replace("_", " ") + " " + detail).strip().capitalize()


def shown():
    shot = pc.state().get("shot")
    if not shot:
        return pc.area()
    return shot["left"], shot["top"], shot["left"] + shot["size"][0], shot["top"] + shot["size"][1]


def watch(seconds):
    """Everything on the screen for that long, about 8 pictures a second."""
    r = reel.Reel(seconds + 2, area=shown())
    end = time.time() + seconds
    while time.time() < end and not pc.stopped():
        time.sleep(0.05)
    r.stop()
    return list(r.frames)


live, live_began, live_last = None, 0.0, 0.0
native_video = False  # True when using a native-video backend (e.g. Gemini)


def watch_live(seconds=2, monitor=None):
    """Records on in the background between calls, so nothing is missed while Claude thinks."""
    global live, live_began, live_last
    seconds = max(0.5, min(15, float(seconds)))
    if monitor:
        look_at(int(monitor))
        if live and live.area != pc.looking:
            live.stop()
    if live is None or not live.on:
        live, live_began = reel.Reel(40, area=shown()), time.time()
        live_last = live_began
    if time.time() - live_began > 600:
        live.stop()
        return [{"type": "text", "text": "Ten minutes of watching are over. Ask if you should go on, and end your turn."}], False
    overlay.show("working", "Watching")
    end, moved = time.time() + 45, None
    while time.time() < end:
        if pc.stopped():
            live.stop()
            return [{"type": "text", "text": "STOPPED by the user. End your turn now."}], True
        live.touch()
        new = live.since(live_last - 0.2)
        moved = moved or next((b[0] for a, b in zip(new, new[1:]) if pc.changed(a[2], b[2]) > reel.MOVED), None)
        # no new pictures: a game is switching the display to full screen, so wait for it
        if moved and time.time() - max(moved, live_last) >= seconds and live.since(live_last):
            break
        time.sleep(0.05)
    if not moved or not live.since(live_last):
        live_last = time.time()
        return [{"type": "text", "text": "Nothing moved for 45 s. Call again to go on watching."}], False
    new = live.since(max(live_last, moved - 0.3))
    live_last = new[-1][0]
    span = f"Live video, {new[0][0] - live_began:.1f} to {live_last - live_began:.1f} s"
    if native_video:
        return reel.video_parts(new, live_began, span, native_video=True), False
    return [{"type": "text", "text": f"{span}, frames in reading "
             "order (don't aim clicks with this):"}, picture(reel.strip(new, live_began))], False


class Work:
    """Steps on the PC, one after another, and what Claude has to know about them."""

    def __init__(self):
        self.notes, self.frames, self.done, self.error, self.last = [], [], [], False, None

    def do(self, s, asked=True):
        """Carry out one step. False if it failed, and then nothing after it may be done. asked: the user said yes to it."""
        overlay.show("working", describe(s))
        self.last = s["do"]
        try:
            if not asked:
                check_asked(s)
            if s["do"] == "watch":
                self.frames += watch(min(10, float(s.get("amount", 3))))
            elif s["do"] == "wait_change":
                self.frames += wait_change(s)
            else:
                note = step(s)
                if note:
                    self.notes.append(note)
        except (SystemExit, ValueError, KeyError, OSError) as e:
            self.fail(describe(s), e)
            return False
        self.done.append(describe(s))
        return True

    def fail(self, what, why):
        self.notes.append(f"Step '{what}' failed, later steps were skipped: {why}")
        self.error = True

    def report(self, use_native_video=None):
        """What happened and how the screen looks now, as content for Claude. The next steps are aimed at this picture."""
        global aim
        if self.last not in (None, "see", "monitor", "windows", "wait", "wait_still", "watch", "wait_text", "wait_change"):
            time.sleep(0.08)
            pc.settle()
        aim = pc.front()
        img, front = pc.capture()
        mons = pc.monitors()
        which = f" of monitor {mons.index(pc.area()) + 1} of {len(mons)}" if len(mons) > 1 and pc.area() in mons else ""
        notes = [*self.notes, f"Front window: {front}. Screenshot {img.width}x{img.height}{which}."]
        content = []
        if self.frames:
            nv = native_video if use_native_video is None else use_native_video
            if nv:
                content = reel.video_parts(self.frames, self.frames[0][0], "What happened", native_video=True)
            else:
                content = [{"type": "text", "text": "What happened, in reading order (don't aim clicks with this):"},
                           picture(reel.strip(self.frames, self.frames[0][0]))]
        return content + [{"type": "text", "text": "\n".join(notes)}, picture(img)]


def computer(steps):
    """All of these steps and then the report."""
    work = Work()
    for s in steps:
        if not work.do(s):
            break
    if pc.stopped():
        return [{"type": "text", "text": "STOPPED by the user. End your turn now."}], True
    return work.report(), work.error


def picture(img):
    return {"type": "image", "mimeType": "image/jpeg", "data": pc.jpeg(img)}


def project_list():
    with sqlite3.connect(f"file:{STATE_DB}?mode=ro", uri=True, timeout=5) as db:
        return project_rows(db)


def project_rows(db):
    return dict(db.execute("select title, workspace_root from projection_projects "
                           "where deleted_at is null and archived_at is null").fetchall())


def folder(name):
    found = project_list()
    hit = next((p for t, p in found.items() if t.lower() == name.lower()), None)
    if not hit:
        raise ValueError(f"no project {name!r}. Projects: {', '.join(found)}")
    return hit


def t3(*args, stdin=None):
    r = subprocess.run([*pc.T3, "thread", *args], input=stdin, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=pc.NO_WINDOW, timeout=90)
    if r.returncode:
        raise ValueError((r.stderr or r.stdout).strip()[-400:])
    return r.stdout


def prompt_agent(agent, project, title, message):
    overlay.show("working", f"Prompting {agent.capitalize()}: {title}")
    provider, model = AGENTS[agent]
    out = json.loads(t3("start", folder(project), "-", "--title", title, "--provider", provider, "--model", model,
                        "--json", stdin=message))
    return f"Started. Thread id {out.get('threadId') or out}"


def threads(project):
    rows = json.loads(t3("list", "--project", folder(project), "--json"))
    return "\n".join(f"{r['threadId']}  {r['status']}  {r['title']}" for r in rows[:25])


def briefing():
    """Runs the user's own command ("briefing" in settings.json) and hands over what it prints."""
    command = settings.get("briefing")
    if not command:
        raise ValueError("no briefing is set up in settings.json")
    r = subprocess.run([os.path.expanduser(x) for x in command], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=pc.NO_WINDOW, timeout=45)
    if r.returncode:
        raise ValueError((r.stderr or r.stdout).strip()[-300:])
    return r.stdout.strip()


def draw(items, seconds=12):
    shot = pc.state()["shot"]
    out = []
    for it in items:
        it = dict(it)
        for name, edge in (("x", "left"), ("y", "top"), ("to_x", "left"), ("to_y", "top")):
            if name in it:
                it[name] = round(shot[edge] + it[name] * shot["scale"])
        out.append(it)
    overlay.draw([shot["left"], shot["top"], *shot["size"]], out, min(900, seconds))
    return "drawn" if items else "cleared"


CALLS = {
    "watch_live": watch_live, "draw": draw, "briefing": briefing, "prompt_agent": prompt_agent, "threads": threads,
    "projects": lambda: "\n".join(f"{t}: {p}" for t, p in project_list().items()),
    "message_thread": lambda thread_id, message: t3("send", thread_id, "-", stdin=message) or "sent",
    "read_thread": lambda thread_id: t3("show", thread_id)[-6000:],
}


def allowed():
    """Jarvis.py sends a request in the pause that probably ends it. Do nothing until the user really was finished,
    and until the steps Claude wrote before this call are done ("acting")."""
    end = time.time() + 60
    while time.time() < end:
        now = pc.state()
        if now.get("guess") == "no":
            return False
        if now.get("guess") is None and not now.get("acting"):
            return True
        time.sleep(0.02)
    return False


def call(name, args):
    if not allowed():
        return {"content": [{"type": "text", "text": "Not done: the user is still talking. End your turn."}], "isError": True}
    try:
        out = CALLS[name](**args)
        content, error = out if isinstance(out, tuple) else ([{"type": "text", "text": str(out)}], False)
    except Exception as e:
        content, error = [{"type": "text", "text": f"{type(e).__name__}: {e}"}], True
    return {"content": content, "isError": error}


def main():
    pc.start_process()
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        if not line.strip():
            continue
        m = json.loads(line)
        if "id" not in m:
            continue
        method, params = m.get("method"), m.get("params") or {}
        reply = {"jsonrpc": "2.0", "id": m["id"]}
        if method == "initialize":
            reply["result"] = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                               "capabilities": {"tools": {}}, "serverInfo": {"name": "pc", "version": "1"}}
        elif method == "tools/list":
            reply["result"] = {"tools": TOOLS}
        elif method == "tools/call":
            reply["result"] = call(params["name"], params.get("arguments") or {})
        elif method == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "unknown method"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
