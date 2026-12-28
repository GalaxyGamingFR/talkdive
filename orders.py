"""Short requests that need no Claude: "scroll down", "next tab", "volume up", "click Settings".

Only whole sentences that can mean one thing, and only what does no harm if it was misheard. Anything else is Claude's.
"""
import re, sys, time
import urllib.parse

MAC = sys.platform == "darwin"
LEAD = r"(?:(?:ok|okay|now|please|just|and|then|can you|could you|will you|would you)\s+)*"
TAIL = r"(?:\s+(?:please|for me|now|a (?:little )?bit|a little|again))*"
CMD = "cmd" if MAC else "ctrl"
KEYS = [  # what is said, the keys, what the orb shows
    (r"copy(?: (?:this|that|it))?", f"{CMD}+c", "Copy"),
    (r"paste(?: (?:this|that|it))?(?: here)?", f"{CMD}+v", "Paste"),
    (r"undo(?: (?:this|that|it))?", f"{CMD}+z", "Undo"),
    (r"redo(?: (?:this|that|it))?", "cmd+shift+z" if MAC else "ctrl+y", "Redo"),
    (r"select (?:all|everything)(?: of it)?", f"{CMD}+a", "Select all"),
    (r"(?:open )?(?:a )?new tab", f"{CMD}+t", "New tab"),
    (r"(?:reopen|bring back) (?:the |that )?(?:last |closed )*tab", f"{CMD}+shift+t", "Reopen tab"),
    (r"(?:go to (?:the )?|switch to (?:the )?)?next tab", "ctrl+tab", "Next tab"),
    (r"(?:go to (?:the )?|switch to (?:the )?)?(?:previous|last) tab", "ctrl+shift+tab", "Previous tab"),
    (r"(?:refresh|reload)(?: (?:the |this )?(?:page|tab))?", f"{CMD}+r", "Reload"),
    (r"go back(?: a page)?|(?:go to (?:the )?)?previous page", "cmd+left" if MAC else "alt+left", "Back"),
    (r"go forward(?: a page)?", "cmd+right" if MAC else "alt+right", "Forward"),
    (r"zoom in", f"{CMD}+=", "Zoom in"),
    (r"zoom out", f"{CMD}+-", "Zoom out"),
    (r"(?:press |hit )escape", "esc", "Escape"),
    (r"(?:go|scroll)(?: back| all the way)? to (?:the )?(?:very )?top(?: of (?:the |this )?page)?",
     "cmd+up" if MAC else "ctrl+home", "Top"),
    (r"(?:go|scroll)(?: all the way)? to (?:the )?(?:very )?bottom(?: of (?:the |this )?page)?",
     "cmd+down" if MAC else "ctrl+end", "Bottom"),
    (r"(?:play|pause|resume)(?: (?:the |my )?(?:music|song|spotify))?", "playpause", "Play or pause"),
    (r"(?:play (?:the )?)?next (?:song|track)|skip(?: (?:this|the)(?: (?:song|track))?)?", "next", "Next song"),
    (r"(?:play (?:the )?)?(?:previous|last) (?:song|track)", "previous", "Previous song"),
    (r"(?:un)?mute (?:the |my )?(?:sound|volume|computer|pc|speakers?)", "mute", "Sound on or off"),
]
KEYS = [(re.compile(LEAD + "(?:" + said + ")" + TAIL, re.I), keys, shown) for said, keys, shown in KEYS]
MEDIA = ("playpause", "next", "previous", "mute")
BROWSER = {"Back", "Forward", "Reload", "New tab", "Reopen tab"}  # these mean something else in other programs
BROWSERS = ("opera", "chrome", "google chrome", "msedge", "microsoft edge", "firefox", "brave", "vivaldi", "arc", "safari", "zen")
SCROLL = re.compile(LEAD + r"scroll (?:(?:a (?:little )?bit|a little|way|further|more) )?(up|down)"
                    r"(?: (?:a lot|more|further|way more|a (?:little )?bit|a little))?" + TAIL, re.I)
VOLUME = re.compile(LEAD + r"(?:turn (?:the |my )?(?:volume|sound|music) (up|down)|turn (up|down) (?:the |my )?(?:volume|sound|music)|"
                    r"(?:the )?volume (up|down)|(louder|quieter))(?: (a lot))?" + TAIL, re.I)
AGAIN = re.compile(LEAD + r"(?:again|more|(?:a (?:little )?bit|a little) more|keep going|do (?:that|it) again|once more)" + TAIL, re.I)
CLICK = re.compile(LEAD + r"(?:click|tap|press)(?: on)?(?: the)? (.+?)(?: (?:button|tab|link))?(?: please| for me| now)*", re.I)
SITES = {"youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
         "github": "https://github.com", "reddit": "https://www.reddit.com", "netflix": "https://www.netflix.com",
         "twitch": "https://www.twitch.tv", "wikipedia": "https://www.wikipedia.org", "google maps": "https://maps.google.com",
         "google drive": "https://drive.google.com", "google docs": "https://docs.google.com"}
SITE = re.compile(LEAD + r"(?:open|go to|launch|show me)(?: up)? (.+?)(?:\.com)?" + TAIL, re.I)
FIND = re.compile(LEAD + r"(?:google|search google for|look up on google) (.+)", re.I)
TUBE = re.compile(LEAD + r"(?:search youtube for (.+)|search (?:for )?(.+) on youtube)", re.I)
# Clicking these can't be taken back, or does something to other people. Claude looks first, and asks.
RISKY = re.compile(r"\b(?:send|sent|submit|post|publish|share|reply|delete|remove|erase|clear|discard|reset|buy|pay|order|purchase|"
                   r"checkout|check|place|confirm|accept|agree|allow|approve|yes|no|ok|okay|sign|log ?(?:in|out|off)|subscribe|"
                   r"unsubscribe|follow|unfollow|block|report|leave|quit|exit|end|close|cancel|install|uninstall|run|execute|"
                   r"overwrite|replace|save|merge|deploy|donate|transfer|withdraw|call|join|enter|return|shut|restart|empty|"
                   r"it|this|that|there|here|one|first|second|third|last|next|and|then|start|stop|continue)\b", re.I)


last = None  # the order before, for "again"
did = []     # what was done here since Claude was last asked, so that it knows


def tidy(text):
    return " ".join(re.sub(r"[^\w\s'%+.-]", " ", text).split()).strip(" .-")


class Order:
    def __init__(self, shown, act, again=False):
        self.shown, self.act, self.again, self.at = shown, act, again, 0.0


def match(text):
    """What to do for these words, or None if they are for Claude."""
    said = tidy(text)
    if last and last.again and time.time() - last.at < 30 and AGAIN.fullmatch(said):
        return last
    m = SCROLL.fullmatch(said)
    if m:
        words = said.lower().split()
        size = 12 if "lot" in words or "way" in words else 3 if "bit" in words or "little" in words else 6
        return Order(f"Scroll {m[1].lower()}", ("scroll", size if m[1].lower() == "up" else -size), True)
    m = VOLUME.fullmatch(said)
    if m:
        up = (m[1] or m[2] or m[3] or m[4]).lower() in ("up", "louder")
        return Order("Louder" if up else "Quieter", ("volume", ("volumeup" if up else "volumedown", 10 if m[5] else 4)), True)
    for pattern, keys, shown in KEYS:
        if pattern.fullmatch(said):
            return Order(shown, ("key", keys), shown in ("Next tab", "Previous tab", "Zoom in", "Zoom out", "Next song", "Undo"))
    m = FIND.fullmatch(said)
    if m:
        return Order("Google: " + m[1], ("open", "https://www.google.com/search?q=" + urllib.parse.quote_plus(m[1])))
    m = TUBE.fullmatch(said)
    if m:
        what = m[1] or m[2]
        return Order("YouTube: " + what, ("open", "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(what)))
    m = CLICK.fullmatch(said)
    if m and len(m[1].split()) <= 4 and len(m[1]) > 2 and not RISKY.search(m[1]):
        return Order(f"Click {m[1]}", ("click", m[1]))
    m = SITE.fullmatch(said)
    if m and m[1].lower() in SITES:  # Jarvis.py has looked for an app of that name first
        return Order("Opening " + m[1], ("open", SITES[m[1].lower()]))
    return None


def do(order, log=lambda text: None):
    """Carry it out. False if it is one for Claude after all: it can say what is in the way."""
    global last
    began = time.time()
    try:
        if not carry_out(order):
            return False
    except (ValueError, SystemExit, OSError) as e:
        log(f"hey Jarvis: could not do {order.shown!r} here: {e}")
        return False
    order.at = time.time()
    last = order
    did.append(order.shown)
    log(f"hey Jarvis: did {order.shown!r} here in {order.at - began:.2f} s")
    return True


def carry_out(order):
    import eyes, pc, tools
    kind, what = order.act
    if kind == "open":
        pc.open_link(what)
        return True
    tools.check_game()
    if kind == "key" and order.shown in BROWSER and not pc.process_name(pc.front()[1]).lower().startswith(BROWSERS):
        return False
    pc.check_allowed()
    pc.looking = None
    tools.aim = pc.front()
    try:
        if kind == "scroll":
            left, top, right, bottom = pc.front_monitor()
            x, y = pc.cursor()
            if not (left <= x < right and top <= y < bottom):
                pc.glide((left + right) // 2, (top + bottom) // 2)
            for _ in range(abs(what)):  # in small steps, so that it can be followed by eye
                pc.send(*pc.wheel_events(1 if what > 0 else -1))
                time.sleep(0.015)
        elif kind == "volume":
            for _ in range(what[1]):
                pc.key(what[0])
        elif kind == "key":
            if what not in MEDIA:
                tools.check_typing(what)
            pc.key(what)
        elif kind == "click":
            img, left, top = pc.screen()
            spots = eyes.exact(eyes.words(img), what)
            if len(spots) != 1:  # not there, or not clear which one
                return False
            a, b, c, d = spots[0]
            tools.check_game()
            tools.check_aim()
            pc.glide(round((a + c) / 2 + left), round((b + d) / 2 + top))
            pc.press_mouse()
    finally:
        pc.done()
    return True
