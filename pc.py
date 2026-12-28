"""Hands for Jarvis (tools.py), also usable by hand: see the screen, click, type, open apps, speak.

  pc.py see                     screenshot of the monitor in use; prints the PNG path
  pc.py click X Y [right|double]   X Y are pixels in the last screenshot
  pc.py scroll X Y N            N > 0 scrolls up, N < 0 down
  pc.py type "text"             types into whatever has focus
  pc.py key ctrl+shift+t        one key or a combination
  pc.py windows                 open windows
  pc.py focus "part of title"   bring a window to the front
  pc.py open "app name"         open an app (or focus it, for a running Minecraft)
  pc.py wait SECONDS            up to 15, for something to load
  pc.py say "text"              speak out loud
Chain steps with "then" to save time:  pc.py click 300 200 then type "hi" then key enter then see

Every action waits while the user is using the mouse or keyboard, and refuses once they say
"hey Jarvis, stop" (the STOP file).
"""
import difflib, functools, json, os, re, sys, threading, time
import overlay, settings
from system import *

HERE = os.path.dirname(os.path.abspath(__file__))
STOP = os.path.join(HERE, "STOP")
STATE = os.path.join(HERE, "pc-state.json")
SHOT = os.path.join(HERE, "screen.png")
MAX_WIDTH = 1440
halt = threading.Event()  # what is being done was overtaken by a new request


def stopped():
    return halt.is_set() or os.path.exists(STOP)


def state():
    with Lock():
        try:
            with open(STATE) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}


def save(**new):
    with Lock():
        text = json.dumps({**state(), **new})
        with open(STATE, "w") as f:
            f.write(text)


def done():
    """Remember that the latest input was ours, not the user's."""
    time.sleep(0.03)
    save(ours=last_input())


def check_allowed():
    end = time.time() + 20
    while True:
        if stopped():
            sys.exit("STOPPED by the user. Do nothing more and end your turn.")
        if idle_ms(state().get("ours", 0)) > 1200:
            return
        if time.time() > end:
            sys.exit("The user is using the mouse or keyboard. Tell them you are waiting, then end your turn.")
        time.sleep(0.2)


def glide(x, y):
    """Move the mouse smoothly in about 0.1 s, so that it can be followed by eye."""
    fx, fy = cursor()
    for i in range(1, 9):
        t = i / 8
        t = t * t * (3 - 2 * t)
        set_cursor(round(fx + (x - fx) * t), round(fy + (y - fy) * t))
        time.sleep(0.01)
    set_cursor(x, y)
    time.sleep(0.03)


def move(x, y):
    s = state().get("shot")
    if not s:
        sys.exit("Take a screenshot first: pc.py see")
    glide(round(s["left"] + float(x) * s["scale"]), round(s["top"] + float(y) * s["scale"]))


looking = None  # a monitor to look at instead of the one with the front window


def area():
    """The monitor being looked at: the one with the front window unless another was chosen."""
    return looking or front_monitor()


def shrink(img):
    scale = max(1.0, img.width / MAX_WIDTH)
    return img.resize((round(img.width / scale), round(img.height / scale))), scale


def capture():
    """(screenshot of the monitor being looked at, title of the front window)"""
    r = area()
    img, scale = shrink(grab(r))
    save(shot={"left": r[0], "top": r[1], "scale": scale, "size": [r[2] - r[0], r[3] - r[1]]})
    return img, title(front()[0])


def jpeg(img):
    """base64 JPEG, as Claude takes it"""
    import base64, io
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=78)
    return base64.b64encode(buf.getvalue()).decode()


def glance(where=None):
    """A tiny grey picture of the monitor in use, to notice change cheaply (about 0.04 s).

    where (left, top, right, bottom) keeps it on one monitor when the user goes to another."""
    import numpy as np
    return np.asarray(grab(where or area()).reduce(8).convert("L"), "i2")


def changed(a, b):
    """Share of the screen that differs between two glances."""
    return 1.0 if a.shape != b.shape else float((abs(a - b) > 12).mean())


def settle(longest=0.8, still=0.12):
    """Return as soon as the screen has stopped changing for `still` seconds."""
    start = calm = time.time()
    last = glance()
    while time.time() - start < longest and not stopped():
        time.sleep(0.03)
        now = glance()
        if changed(last, now) > 0.004:
            calm = time.time()
        last = now
        if time.time() - calm >= still:
            break


def screen():
    """Full-size picture of the monitor being looked at, with its left and top edge."""
    r = area()
    return grab(r), r[0], r[1]


def see():
    img, front = capture()
    img.save(SHOT)
    print(f"{SHOT}  ({img.width}x{img.height}; front window: {front!r})")


def click(x, y, kind="left"):
    move(x, y)
    press_mouse(kind)


def press_mouse(kind="left"):
    for n in range(2 if kind == "double" else 1):
        down, up = click_events(kind, n + 1)
        send(*down)
        time.sleep(0.04)
        send(*up)
        time.sleep(0.06)


def scroll(x, y, n):
    move(x, y)
    send(*wheel_events(int(n)))


def type_text(text, still_ok=lambda: None):
    for n, ch in enumerate(text):
        if n % 5 == 0 or ch == "\n":
            if stopped():
                raise ValueError("stopped by the user")
            still_ok()
        send(*char_events(ch))
        time.sleep(0.008)


def key(combo):
    try:
        down, up = key_events([k.strip() for k in combo.lower().split("+")])
    except ValueError as e:
        sys.exit(f"Unknown key {str(e)!r}. Known: letters, digits, {', '.join(KEYS)}")
    send(*down)
    time.sleep(0.04)
    send(*up)


def focus(part):
    hit = next((w for w in windows() if part.lower() in w[1].lower()), None)
    return hit[1] if hit and raise_window(hit[0]) else None


# What the user calls it -> what the system calls it. Add your own in settings.json.
NAMES = {"roblox": "roblox player", "studio": "roblox studio", "chat gpt": "chatgpt", "vs code": "visual studio code",
         "vscode": "visual studio code", **ALIASES, **settings.get("app_aliases", {})}
start_apps = functools.lru_cache(1)(apps)


def find_app(name):
    """(display name, AppID) or None. Only confident matches: a wrong guess is worse than asking the agent."""
    name = re.sub(r"^(?:the|my|up)\s+|\s+app$", "", name.lower().strip(" .,!?"))
    known = start_apps()
    for want in (NAMES.get(name), name):
        if want and want in known:
            return known[want]
    starts = [n for n in known if n.startswith(name + " ")]
    if len(starts) == 1:
        return known[starts[0]]
    close = difflib.get_close_matches(name, known, 1, 0.85)
    return known[close[0]] if close else None


def open_app(name):
    """Returns what was opened, or None if no app clearly matches."""
    if "minecraft" in name.lower():
        running = next((t for _, t in windows() if re.match(r"(?:lunar client|minecraft).*\d\.\d", t, re.I)), None)
        if running and focus(running):
            return "Minecraft"
    app = find_app(name)
    if not app:
        return None
    launch(app[1])
    return app[0]


def say(text):
    import speech
    try:
        return speech.say(text, lambda: os.path.exists(STOP))
    except Exception as e:  # better the computer's own voice than none
        with open(os.path.join(HERE, "HeyClaude.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%dT%H:%M:%S  ") + f"voice failed, using the plain one: {type(e).__name__} {e}\n")
    plain_voice(text, lambda: os.path.exists(STOP))


def wait(seconds):
    time.sleep(min(15.0, float(seconds)))


def main():
    start_process()
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    steps = [[]]
    for a in sys.argv[1:]:
        steps.append([]) if a == "then" else steps[-1].append(a)
    for step in filter(None, steps):
        do(step[0], step[1:])


def do(cmd, args):
    if cmd == "see":
        return see()
    if cmd == "windows":
        return print("\n".join(t for _, t in windows()))
    if cmd == "say":
        overlay.show("done", " ".join(args))
        return say(" ".join(args))
    actions = {"click": click, "scroll": scroll, "type": type_text, "key": key, "focus": focus, "open": open_app,
               "wait": wait}
    if cmd not in actions:
        sys.exit(__doc__)
    check_allowed()
    overlay.show("working", " ".join([cmd, *args]))
    try:
        result = actions[cmd](*args)
    finally:
        done()
    if cmd in ("focus", "open") and not result:
        sys.exit("No match. Try pc.py windows, or look at the screen.")
    print(result or "ok")


if __name__ == "__main__":
    main()
