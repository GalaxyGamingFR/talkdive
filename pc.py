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
import overlay, settings
import ctypes, difflib, functools, json, os, re, subprocess, sys, time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
STOP = os.path.join(HERE, "STOP")
STATE = os.path.join(HERE, "pc-state.json")
SHOT = os.path.join(HERE, "screen.png")
MAX_WIDTH = 1440
NO_WINDOW = 0x08000000

user32 = ctypes.WinDLL("user32")
kernel32 = ctypes.WinDLL("kernel32")
user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
kernel32.GetTickCount.restype = wintypes.DWORD
kernel32.OpenProcess.restype = wintypes.HANDLE


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    class U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", U)]


class LASTINPUT(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT),
                ("flags", wintypes.DWORD)]


KEYS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
        "space": 0x20, "backspace": 0x08, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21,
        "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "insert": 0x2D,
        "playpause": 0xB3, "next": 0xB0, "previous": 0xB1, "mute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
        ",": 0xBC, ".": 0xBE, "/": 0xBF, "-": 0xBD, "=": 0xBB,
        **{f"f{n}": 0x6F + n for n in range(1, 25)}}


class Lock:
    """Jarvis.py and tools.py both use the state file: without this one wiped what the other had just saved."""
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel32.CreateMutexW(None, False, "JarvisState"))

    def __enter__(self):
        kernel32.WaitForSingleObject(self.handle, 2000)

    def __exit__(self, *_):
        kernel32.ReleaseMutex(self.handle)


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


def idle_ms():
    """Milliseconds since the user last touched the mouse or keyboard; our own input does not count."""
    li = LASTINPUT(ctypes.sizeof(LASTINPUT))
    user32.GetLastInputInfo(ctypes.byref(li))
    if 0 <= li.time - state().get("ours", 0) < 80 or li.time == state().get("ours", 0):
        return 1 << 30
    return (kernel32.GetTickCount() - li.time) & 0xFFFFFFFF


def check_allowed():
    end = time.time() + 20
    while True:
        if os.path.exists(STOP):
            sys.exit("STOPPED by the user. Do nothing more and end your turn.")
        if idle_ms() > 1200:
            return
        if time.time() > end:
            sys.exit("The user is using the mouse or keyboard. Tell them you are waiting, then end your turn.")
        time.sleep(0.2)


def done():
    time.sleep(0.03)
    li = LASTINPUT(ctypes.sizeof(LASTINPUT))
    user32.GetLastInputInfo(ctypes.byref(li))
    save(ours=li.time)


def send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        sys.exit("Windows blocked the input (the window may be running as administrator).")


def mouse(flags, data=0):
    return INPUT(0, INPUT.U(mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)))


def vk(code, up=False):
    ext = 1 if code in (0x5B, *range(0x21, 0x29), 0x2D, 0x2E) or code >= 0xA6 and code <= 0xB7 else 0
    return INPUT(1, INPUT.U(ki=KEYBDINPUT(code, user32.MapVirtualKeyW(code, 0), ext | (2 if up else 0), 0, 0)))


def glide(x, y):
    """Move the mouse smoothly in about 0.1 s, so that it can be followed by eye."""
    at = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(at))
    for i in range(1, 9):
        t = i / 8
        t = t * t * (3 - 2 * t)
        user32.SetCursorPos(round(at.x + (x - at.x) * t), round(at.y + (y - at.y) * t))
        time.sleep(0.01)
    user32.SetCursorPos(x, y)
    time.sleep(0.03)


def move(x, y):
    s = state().get("shot")
    if not s:
        sys.exit("Take a screenshot first: pc.py see")
    glide(round(s["left"] + float(x) * s["scale"]), round(s["top"] + float(y) * s["scale"]))


looking = None  # a monitor to look at instead of the one with the front window


def rect(handle):
    mon = MONITORINFO(ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(wintypes.HANDLE(handle), ctypes.byref(mon))
    r = mon.monitor
    return r.left, r.top, r.right, r.bottom


def monitors():
    """(left, top, right, bottom) of every monitor, from left to right."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.c_void_p, wintypes.LPARAM)
    def each(handle, *_):
        found.append(rect(handle))
        return True

    user32.EnumDisplayMonitors(None, None, each, 0)
    return sorted(found)


def area():
    """The monitor being looked at: the one with the front window unless another was chosen."""
    return looking or rect(user32.MonitorFromWindow(user32.GetForegroundWindow(), 2))


def grab(where):
    from PIL import ImageGrab
    return ImageGrab.grab(where, all_screens=True)


def shrink(img):
    scale = max(1.0, img.width / MAX_WIDTH)
    return img.resize((round(img.width / scale), round(img.height / scale))), scale


def capture():
    """(screenshot of the monitor being looked at, title of the front window)"""
    r = area()
    img, scale = shrink(grab(r))
    save(shot={"left": r[0], "top": r[1], "scale": scale, "size": [r[2] - r[0], r[3] - r[1]]})
    return img, title(user32.GetForegroundWindow())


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
    while time.time() - start < longest and not os.path.exists(STOP):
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
    down, up = (0x08, 0x10) if kind == "right" else (0x02, 0x04)
    for _ in range(2 if kind == "double" else 1):
        send(mouse(down))
        time.sleep(0.04)
        send(mouse(up))
        time.sleep(0.06)


def scroll(x, y, n):
    move(x, y)
    send(mouse(0x0800, int(n) * 120))


def type_text(text, still_ok=lambda: None):
    for n, ch in enumerate(text):
        if n % 5 == 0 or ch == "\n":
            still_ok()
        if ch == "\n":
            send(vk(0x0D), vk(0x0D, True))
            continue
        raw = ch.encode("utf-16-le")
        for i in range(0, len(raw), 2):
            u = int.from_bytes(raw[i:i + 2], "little")
            send(INPUT(1, INPUT.U(ki=KEYBDINPUT(0, u, 4, 0, 0))), INPUT(1, INPUT.U(ki=KEYBDINPUT(0, u, 6, 0, 0))))
        time.sleep(0.008)


def key(combo):
    codes = []
    for name in combo.lower().split("+"):
        code = KEYS.get(name) or (ord(name.upper()) if len(name) == 1 and name.isalnum() else None)
        if not code:
            sys.exit(f"Unknown key {name!r}. Known: letters, digits, {', '.join(KEYS)}")
        codes.append(code)
    send(*[vk(c) for c in codes])
    time.sleep(0.04)
    send(*[vk(c, True) for c in reversed(codes)])


def front():
    """(window handle, process id) of the window in front."""
    hwnd, pid = user32.GetForegroundWindow(), wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return hwnd, pid.value


def process_name(pid):
    handle = kernel32.OpenProcess(0x1000, False, pid)
    buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    ok = handle and kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, buf, ctypes.byref(n))
    kernel32.CloseHandle(wintypes.HANDLE(handle))
    return os.path.basename(buf.value).lower() if ok else ""


def title(hwnd):
    buf = ctypes.create_unicode_buffer(300)
    user32.GetWindowTextW(wintypes.HWND(hwnd), buf, 300)
    return buf.value


def windows():
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        cloaked = wintypes.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
        if user32.IsWindowVisible(wintypes.HWND(hwnd)) and title(hwnd) and not cloaked.value:
            found.append((hwnd, title(hwnd)))
        return True

    user32.EnumWindows(each, 0)
    return found


def focus(part):
    hit = next((w for w in windows() if part.lower() in w[1].lower()), None)
    if not hit:
        return None
    hwnd = wintypes.HWND(hit[0])
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    send(vk(0xE8), vk(0xE8, True))  # unassigned key: lets Windows accept the focus change
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.3)
    return hit[1] if user32.GetForegroundWindow() == hit[0] else None


# What the user calls it -> what the Start menu calls it. Add your own in settings.json.
ALIASES = {"roblox": "roblox player", "studio": "roblox studio",
           "t3": "t3 code (beta)", "t3 code": "t3 code (beta)", "chat gpt": "chatgpt", "vs code": "visual studio code",
           "vscode": "visual studio code", "files": "file explorer", **settings.get("app_aliases", {})}


@functools.lru_cache(1)
def start_apps():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                         capture_output=True, creationflags=NO_WINDOW, timeout=30).stdout.decode("utf-8", "replace")
    return {a["Name"].lower(): (a["Name"], a["AppID"]) for a in json.loads(out)}


def find_app(name):
    """(display name, AppID) or None. Only confident matches: a wrong guess is worse than asking the agent."""
    name = re.sub(r"^(?:the|my|up)\s+|\s+app$", "", name.lower().strip(" .,!?"))
    apps = start_apps()
    for want in (ALIASES.get(name), name):
        if want and want in apps:
            return apps[want]
    starts = [n for n in apps if n.startswith(name + " ")]
    if len(starts) == 1:
        return apps[starts[0]]
    close = difflib.get_close_matches(name, apps, 1, 0.85)
    return apps[close[0]] if close else None


def open_app(name):
    """Returns what was opened, or None if no app clearly matches."""
    if "minecraft" in name.lower():
        running = next((t for _, t in windows() if re.match(r"(?:lunar client|minecraft).*\d\.\d", t, re.I)), None)
        if running and focus(running):
            return "Minecraft"
    app = find_app(name)
    if not app:
        return None
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app[1]], creationflags=NO_WINDOW)
    return app[0]


def say(text):
    import speech
    try:
        return speech.say(text, lambda: os.path.exists(STOP))
    except Exception as e:  # better the old Windows voice than none
        with open(os.path.join(HERE, "HeyClaude.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%dT%H:%M:%S  ") + f"voice failed, using the Windows one: {type(e).__name__} {e}\n")
    import comtypes.client
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    voice.Rate = 2
    voice.Speak(text, 1)  # async, so that "stop" can cut it off
    while not voice.WaitUntilDone(100):
        if os.path.exists(STOP):
            voice.Speak("", 3)
            break


def wait(seconds):
    time.sleep(min(15.0, float(seconds)))


def main():
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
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
