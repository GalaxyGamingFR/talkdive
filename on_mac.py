"""Everything Jarvis needs from macOS (14.4 or newer). on_windows.py does the same jobs, with the same names.

Coordinates are points from the top left corner of the main screen, and pictures have one pixel per point.
"""
import ctypes, fcntl, glob, os, shutil, struct, subprocess, tempfile, threading, time
import AppKit, ApplicationServices as AX, Foundation, Quartz, ScreenCaptureKit, Vision

NO_WINDOW = 0
FONT = "/System/Library/Fonts/Supplemental/Arial.ttf"
BOLD = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
CLAUDE = shutil.which("claude") or "~/.local/bin/claude"
T3 = [os.path.expanduser("~/.t3/bin/t3")]
TOP = 34          # how far from the top of the screen the orb sits: below the menu bar
ALIASES = {"files": "finder", "settings": "system settings", "system preferences": "system settings"}
HERE = os.path.dirname(os.path.abspath(__file__))

KEYS = {"cmd": 0x37, "command": 0x37, "win": 0x37, "shift": 0x38, "alt": 0x3A, "option": 0x3A, "ctrl": 0x3B, "control": 0x3B,
        "enter": 0x24, "return": 0x24, "tab": 0x30, "space": 0x31, "backspace": 0x33, "delete": 0x75, "esc": 0x35, "escape": 0x35,
        "home": 0x73, "end": 0x77, "pageup": 0x74, "pagedown": 0x79, "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
        ",": 0x2B, ".": 0x2F, "/": 0x2C, "-": 0x1B, "=": 0x18,
        **dict(zip("asdfhgzxcv", range(10))), "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
        "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32,
        "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
        **dict(zip((f"f{n}" for n in range(1, 21)), (0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D, 0x67, 0x6F,
                                                     0x69, 0x6B, 0x71, 0x6A, 0x40, 0x4F, 0x50, 0x5A)))}
MEDIA = {"volumeup": 0, "volumedown": 1, "mute": 7, "playpause": 16, "next": 17, "previous": 18}  # not ordinary keys
FLAGS = {0x37: Quartz.kCGEventFlagMaskCommand, 0x38: Quartz.kCGEventFlagMaskShift,
         0x3A: Quartz.kCGEventFlagMaskAlternate, 0x3B: Quartz.kCGEventFlagMaskControl}


class Lock:
    """Jarvis.py and tools.py both use the state file: without this one wiped what the other had just saved."""
    inside, depth, file = threading.RLock(), 0, None

    def __enter__(self):
        Lock.inside.acquire()
        if Lock.depth == 0:
            Lock.file = open(os.path.join(tempfile.gettempdir(), "talkdive-state.lock"), "w")
            fcntl.flock(Lock.file, fcntl.LOCK_EX)
        Lock.depth += 1

    def __exit__(self, *_):
        Lock.depth -= 1
        if Lock.depth == 0:
            Lock.file.close()
        Lock.inside.release()


def start_process():
    """Nothing to prepare on a Mac."""


def start_thread():
    """Nothing to prepare on a Mac."""


def only_one(name):
    """False if this program is already running."""
    only_one.file = open(os.path.join(tempfile.gettempdir(), name + ".lock"), "w")
    try:
        fcntl.flock(only_one.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def permissions():
    """Ask for what macOS protects. It asks for the microphone by itself. Afterwards Jarvis has to be started again."""
    missing = []
    if not AX.AXIsProcessTrustedWithOptions({AX.kAXTrustedCheckOptionPrompt: True}):
        missing.append("Accessibility")
    if not Quartz.CGPreflightScreenCaptureAccess():
        Quartz.CGRequestScreenCaptureAccess()
        missing.append("Screen & System Audio Recording")
    if missing:
        print("Allow this in System Settings > Privacy & Security, then start Jarvis again: " + ", ".join(missing), flush=True)


# ---- mouse and keyboard

def last_input():
    """When the mouse or keyboard was last used, in milliseconds."""
    ago = Quartz.CGEventSourceSecondsSinceLastEventType(Quartz.kCGEventSourceStateHIDSystemState, 0xFFFFFFFF)
    return round((time.time() - ago) * 1000)


def idle_ms(ours):
    """Milliseconds since the user last touched the mouse or keyboard; our own input, last at `ours`, does not count."""
    last = last_input()
    return 1 << 30 if abs(last - ours) < 80 else time.time() * 1000 - last


_held = None  # the mouse button that is down


class _Click:
    """Made when it is sent, because it has to carry the place where the mouse is by then."""

    def __init__(self, kind, down, count):
        self.kind, self.down, self.count = kind, down, count


def _click(kind, down, count):
    left = kind != "right"
    event = {(True, True): Quartz.kCGEventLeftMouseDown, (True, False): Quartz.kCGEventLeftMouseUp,
             (False, True): Quartz.kCGEventRightMouseDown, (False, False): Quartz.kCGEventRightMouseUp}[left, down]
    e = Quartz.CGEventCreateMouseEvent(None, event, cursor(), Quartz.kCGMouseButtonLeft if left else Quartz.kCGMouseButtonRight)
    Quartz.CGEventSetIntegerValueField(e, Quartz.kCGMouseEventClickState, count)
    return e


def send(*events):
    global _held
    if not AX.AXIsProcessTrusted():
        raise SystemExit("macOS blocked the input: allow Accessibility in System Settings > Privacy & Security.")
    for e in events:
        if isinstance(e, _Click):
            _held = e.kind if e.down else None
            e = _click(e.kind, e.down, e.count)
        elif isinstance(e, AppKit.NSEvent):
            e = e.CGEvent()
        Quartz.CGEventPost(Quartz.kCGSessionEventTap, e)


def click_events(kind, count=1):
    """(press, release) of a mouse button. count is 2 for the second click of a double click."""
    return [_Click(kind, True, count)], [_Click(kind, False, count)]


def wheel_events(n):
    return [Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, n * 3)]


def char_events(ch):
    out = []
    for down in (True, False):
        e = Quartz.CGEventCreateKeyboardEvent(None, 0x24 if ch == "\n" else 0, down)
        Quartz.CGEventSetFlags(e, 0)
        if ch != "\n":
            Quartz.CGEventKeyboardSetUnicodeString(e, len(ch.encode("utf-16-le")) // 2, ch)
        out.append(e)
    return out


def key_events(names):
    """(presses, releases) for a combination such as ["cmd", "l"]. ValueError names a key it does not know."""
    if len(names) == 1 and names[0] in MEDIA:
        code = MEDIA[names[0]]
        return [[AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            14, (0, 0), state << 8, 0, 0, None, 8, code << 16 | state << 8, -1)] for state in (0xA, 0xB)]
    codes = []
    for name in names:
        if name not in KEYS:
            raise ValueError(name)
        codes.append(KEYS[name])
    down, up, flags = [], [], 0
    for c in codes:
        flags |= FLAGS.get(c, 0)
        down.append(_key(c, True, flags))
    for c in reversed(codes):
        flags &= ~FLAGS.get(c, 0)
        up.append(_key(c, False, flags))
    return down, up


def _key(code, down, flags=0):
    e = Quartz.CGEventCreateKeyboardEvent(None, code, down)
    if 0x7A <= code <= 0x7E or code in (0x73, 0x74, 0x75, 0x77, 0x79) or code >= 0x60:
        flags |= Quartz.kCGEventFlagMaskSecondaryFn  # how a real keyboard sends arrows and function keys
    Quartz.CGEventSetFlags(e, flags)
    return e


def cursor():
    at = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return round(at.x), round(at.y)


def set_cursor(x, y):
    kind, button = Quartz.kCGEventMouseMoved, Quartz.kCGMouseButtonLeft
    if _held:
        kind = Quartz.kCGEventLeftMouseDragged if _held != "right" else Quartz.kCGEventRightMouseDragged
        button = Quartz.kCGMouseButtonLeft if _held != "right" else Quartz.kCGMouseButtonRight
    Quartz.CGEventPost(Quartz.kCGSessionEventTap, Quartz.CGEventCreateMouseEvent(None, kind, (x, y), button))


def esc_down():
    return bool(Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateCombinedSessionState, 0x35))


# ---- screens

def _displays():
    """{(left, top, right, bottom): display id}"""
    out = {}
    for d in Quartz.CGGetActiveDisplayList(16, None, None)[1]:
        b = Quartz.CGDisplayBounds(d)
        x, y = round(b.origin.x), round(b.origin.y)
        out[x, y, x + round(b.size.width), y + round(b.size.height)] = d
    return out


def monitors():
    """(left, top, right, bottom) of every monitor, from left to right."""
    return sorted(_displays())


def front_monitor():
    """The monitor that shows most of the window in front."""
    window, mons = front()[0], monitors()
    for w in _windows():
        if w["kCGWindowNumber"] == window:
            b = w["kCGWindowBounds"]
            x, y, x2, y2 = b["X"], b["Y"], b["X"] + b["Width"], b["Y"] + b["Height"]
            return max(mons, key=lambda m: max(0, min(x2, m[2]) - max(x, m[0])) * max(0, min(y2, m[3]) - max(y, m[1])))
    return next((m for m, d in _displays().items() if d == Quartz.CGMainDisplayID()), mons[0])


def _wait_for(start, seconds=5):
    """Calls start(callback), and waits for what macOS hands to the callback."""
    got, ready = [], threading.Event()

    def callback(result, error):
        got[:] = [result, error]
        ready.set()
    start(callback)
    if not ready.wait(seconds):
        raise OSError("macOS did not answer")
    if got[1] is not None or got[0] is None:
        raise OSError(f"no picture of the screen: {got[1]}")
    return got[0]


_filters, _filters_at = {}, 0.0
OVERLAY = os.path.join(HERE, "overlay.pid")  # the program whose windows are left out of screenshots


def _filter(where):
    """What to record for that monitor. Kept for a few seconds, because asking takes longer than taking the picture."""
    global _filters, _filters_at
    if time.time() - _filters_at > 5:
        _filters, _filters_at = {}, time.time()
    if where not in _filters:
        content = _wait_for(lambda done: ScreenCaptureKit.SCShareableContent.
                            getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(False, False, done))
        ids = _displays()
        display = next((d for d in content.displays() if d.displayID() == ids.get(where)), None)
        if display is None:
            raise OSError("that monitor is gone")
        ours = 0
        if not os.environ.get("JARVIS_SHOW_IN_SCREENSHOTS"):
            try:
                with open(OVERLAY) as f:
                    ours = int(f.read())
            except (OSError, ValueError):
                pass
        hidden = [w for w in content.windows() if w.owningApplication() and w.owningApplication().processID() == ours]
        _filters[where] = ScreenCaptureKit.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, hidden)
    return _filters[where]


def grab(where):
    """Picture of that monitor, one pixel per point."""
    from PIL import Image
    w, h = where[2] - where[0], where[3] - where[1]
    how = ScreenCaptureKit.SCStreamConfiguration.alloc().init()
    how.setWidth_(w)
    how.setHeight_(h)
    how.setShowsCursor_(False)
    try:
        picture = _wait_for(lambda done: ScreenCaptureKit.SCScreenshotManager.
                            captureImageWithFilter_configuration_completionHandler_(_filter(tuple(where)), how, done))
    except OSError:
        _filters.clear()
        raise
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(picture))
    size = Quartz.CGImageGetWidth(picture), Quartz.CGImageGetHeight(picture)
    img = Image.frombuffer("RGB", size, bytes(data), "raw", "BGRX", Quartz.CGImageGetBytesPerRow(picture), 1)
    return img if size == (w, h) else img.resize((w, h))


# ---- windows and apps

def _windows():
    """Ordinary windows on the screen, the one in front first."""
    found = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []
    return [w for w in found if w["kCGWindowLayer"] == 0 and w.get("kCGWindowAlpha", 1) > 0]


def _ask(element, name):
    error, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return value if error == 0 else None


def front():
    """(window number, process id) of the window in front. The number is 0 if that app has no window open."""
    app = _ask(AX.AXUIElementCreateSystemWide(), "AXFocusedApplication")
    pid = AX.AXUIElementGetPid(app, None)[1] if app is not None else None
    found = _windows()
    if pid is None:
        return (found[0]["kCGWindowNumber"], found[0]["kCGWindowOwnerPID"]) if found else (0, 0)
    return next((w["kCGWindowNumber"] for w in found if w["kCGWindowOwnerPID"] == pid), 0), pid


_libproc = ctypes.CDLL("/usr/lib/libproc.dylib")


def process_name(pid):
    """In lower case. For an app the name of the app, also for its helpers: "discord", "visual studio code"."""
    buf = ctypes.create_string_buffer(4096)
    if _libproc.proc_pidpath(pid, buf, 4096) <= 0:
        return ""
    path = buf.value.decode(errors="replace")
    app = next((part[:-4] for part in path.split("/") if part.endswith(".app")), None)
    return (app or os.path.basename(path)).lower()


def _title(w):
    name, app = w.get("kCGWindowName") or "", w.get("kCGWindowOwnerName") or ""
    return name if app in name else f"{name} - {app}" if name else app


def title(window):
    return next((_title(w) for w in _windows() if w["kCGWindowNumber"] == window), "")


def windows():
    return [(w["kCGWindowNumber"], _title(w)) for w in _windows() if w.get("kCGWindowName")]


def is_app(pid, name):
    """Whether that process is the app that was opened under this name."""
    return process_name(pid) == name.lower()


def raise_window(window):
    """Bring it to the front. Returns whether that worked."""
    hit = next((w for w in _windows() if w["kCGWindowNumber"] == window), None)
    if not hit:
        return False
    app = AX.AXUIElementCreateApplication(hit["kCGWindowOwnerPID"])
    for w in _ask(app, "AXWindows") or []:
        if _ask(w, "AXTitle") == hit.get("kCGWindowName"):
            AX.AXUIElementPerformAction(w, "AXRaise")
            break
    AX.AXUIElementSetAttributeValue(app, "AXFrontmost", True)
    time.sleep(0.4)
    return front()[1] == hit["kCGWindowOwnerPID"]


def apps():
    """{name in lower case: (name, what launch() takes)}"""
    found = ["/System/Library/CoreServices/Finder.app"]
    for folder in ("/System/Applications", "/System/Applications/Utilities", "/System/Cryptexes/App/System/Applications",
                   "/Applications", "/Applications/*", os.path.expanduser("~/Applications")):
        found += [p for p in glob.glob(folder + "/*.app") if ".app/" not in p]
    return {os.path.basename(p)[:-4].lower(): (os.path.basename(p)[:-4], p) for p in found}


def launch(app):
    subprocess.Popen(["open", "-a", app])


def open_link(address):
    subprocess.Popen(["open", address])


def beep():
    subprocess.Popen(["afplay", "/System/Library/Sounds/Tink.aiff"])


def plain_voice(text, stopped):
    """The voice that comes with macOS."""
    p = subprocess.Popen(["say", "--", text])
    while p.poll() is None:
        if stopped():
            p.kill()
        time.sleep(0.1)


# ---- microphones, through Core Audio

_audio = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")


class _Address(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


def _audio_numbers(thing, selector):
    """A property of an audio object as a tuple of 32 bit numbers."""
    code = lambda s: struct.unpack(">I", s.encode())[0]
    where, size = _Address(code(selector), code("glob"), 0), ctypes.c_uint32()
    if _audio.AudioObjectGetPropertyDataSize(thing, ctypes.byref(where), 0, None, ctypes.byref(size)):
        return ()
    data = (ctypes.c_uint32 * (size.value // 4))()
    if _audio.AudioObjectGetPropertyData(thing, ctypes.byref(where), 0, None, ctypes.byref(size), data):
        return ()
    return tuple(data[:size.value // 4])


def mic_users():
    """Names of the programs that are using a microphone right now."""
    return {process_name(_audio_numbers(p, "ppid")[0]) for p in _audio_numbers(1, "prs#")
            if any(_audio_numbers(p, "piri")) and _audio_numbers(p, "ppid")}


try:
    _cmio = ctypes.CDLL("/System/Library/Frameworks/CoreMediaIO.framework/CoreMediaIO")
except OSError:
    _cmio = None


def camera_users():
    """Returns {'camera'} if any macOS camera device is currently running (via CoreMediaIO)."""
    if not _cmio:
        return set()
    code = lambda s: struct.unpack(">I", s.encode())[0]
    addr = _Address(code("dev#"), code("glob"), 0)
    size = ctypes.c_uint32()
    if _cmio.CMIOObjectGetPropertyDataSize(1, ctypes.byref(addr), 0, None, ctypes.byref(size)) or size.value < 4:
        return set()
    devs = (ctypes.c_uint32 * (size.value // 4))()
    used = ctypes.c_uint32()
    if _cmio.CMIOObjectGetPropertyData(1, ctypes.byref(addr), 0, None, size.value, ctypes.byref(used), devs):
        return set()
    run_addr = _Address(code("gone"), code("glob"), 0)
    for dev in devs[:used.value // 4]:
        flag = ctypes.c_uint32()
        out = ctypes.c_uint32()
        if not _cmio.CMIOObjectGetPropertyData(dev, ctypes.byref(run_addr), 0, None, 4, ctypes.byref(out), ctypes.byref(flag)):
            if flag.value:
                return {"camera"}
    return set()


def mics():
    """Changes when a microphone is plugged in or out, or when another one becomes the default."""
    return _audio_numbers(1, "dev#") + _audio_numbers(1, "dIn ")


def extra_mics():
    """Whether to listen to the other microphones too. On a Mac that would switch on a nearby iPhone."""
    return False


def mute(on):
    """Hold F20, which Discord can use as push to mute."""
    Quartz.CGEventPost(Quartz.kCGSessionEventTap, _key(KEYS["f20"], on))


# ---- reading words

def words(img):
    """[[(word, left, top, right, bottom), ...] per line], in pixels of img."""
    import io
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    ask = Vision.VNRecognizeTextRequest.alloc().init()
    ask.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    ask.setUsesLanguageCorrection_(False)
    data = Foundation.NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
    reader = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
    ok, error = reader.performRequests_error_([ask], None)
    if not ok:
        raise ValueError(f"macOS could not read the screen: {error}")
    lines = []
    for line in ask.results() or []:
        best = line.topCandidates_(1)[0]
        text, row, at = best.string(), [], 0
        for word in text.split():
            at = text.index(word, at)
            # Counted the way macOS counts, in which an emoji is two characters
            start, length = len(text[:at].encode("utf-16-le")) // 2, len(word.encode("utf-16-le")) // 2
            box, _ = best.boundingBoxForRange_error_((start, length), None)
            at += len(word)
            if box is None:
                continue
            b = box.boundingBox()  # from 0 to 1, counted from the bottom left
            row.append((word, b.origin.x * img.width, (1 - b.origin.y - b.size.height) * img.height,
                        (b.origin.x + b.size.width) * img.width, (1 - b.origin.y) * img.height))
        if row:
            lines.append(row)
    return lines


# ---- dictating into T3 Code

DICTATION = ("cmd", "shift", "d")  # start or stop
SEND = ("enter",)
TO_END = ("cmd", "down")
BACKSPACE = ("backspace",)
_recording, _asked = False, 0.0


def is_recording():
    """Whether T3 Code is listening. Discord is muted meanwhile, which DictationMute.exe does on Windows."""
    global _recording, _asked
    if time.time() - _asked > 0.15:
        now = any(n.startswith("t3 code") for n in mic_users())
        if now != _recording:
            mute(now)
        _recording, _asked = now, time.time()
    return _recording


def _find_app(prefix):
    """(process id, window number)"""
    return next(((w["kCGWindowOwnerPID"], w["kCGWindowNumber"]) for w in _windows()
                 if process_name(w["kCGWindowOwnerPID"]).startswith(prefix.lower())), None)


def press(keys, app="T3 Code"):
    """Focus T3 Code and tap the keys. Never types into another window."""
    found = _find_app(app)
    if not found:
        return "window not found"
    if front()[1] != found[0] and not raise_window(found[1]):
        return "macOS refused to focus the window"
    down, up = key_events(list(keys))
    send(*down)
    time.sleep(0.05)
    send(*up)
    return None


class MessageBox:
    """T3 Code's message box, read through accessibility (no clipboard)."""

    def __init__(self):
        self.app = AX.AXUIElementCreateApplication(_find_app("T3 Code")[0])
        AX.AXUIElementSetAttributeValue(self.app, "AXManualAccessibility", True)  # Electron apps only answer after this

    def transcript_done(self):
        """The mic button only has this name when dictation is completely finished."""
        todo = [self.app]
        while todo:
            e = todo.pop()
            if "Start voice input" in (_ask(e, "AXDescription"), _ask(e, "AXTitle")):
                return True
            todo += _ask(e, "AXChildren") or []
        return False

    def text(self):
        """Text of the message box, or None if the cursor is somewhere else."""
        e = _ask(self.app, "AXFocusedUIElement")
        if e is None or not any("composer-tiptap" in c for c in _ask(e, "AXDOMClassList") or []):
            return None
        value = _ask(e, "AXValue")
        return None if value is None else str(value).rstrip("\n")

    def press(self, *keys):
        return press(keys)


# ---- windows that show pictures (used by overlay.py, which is a program of its own on a Mac)

class Layer:
    """A borderless window with real transparency."""

    def __init__(self):
        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)  # no icon in the Dock
        self.window = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (1, 1)), AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel,
            AppKit.NSBackingStoreBuffered, False)
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(AppKit.NSColor.clearColor())
        self.window.setHasShadow_(False)
        self.window.setIgnoresMouseEvents_(True)
        self.window.setHidesOnDeactivate_(False)
        self.window.setReleasedWhenClosed_(False)
        self.window.setLevel_(AppKit.NSScreenSaverWindowLevel)
        self.window.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces |
                                           AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary |
                                           AppKit.NSWindowCollectionBehaviorStationary)
        self.view = AppKit.NSImageView.alloc().init()
        self.window.setContentView_(self.view)
        self.size, self.visible = (1, 1), False
        with open(OVERLAY, "w") as f:
            f.write(str(os.getpid()))

    def paint(self, img, x, y):
        import io
        buf = io.BytesIO()
        img.save(buf, "TIFF")
        data = Foundation.NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
        picture = AppKit.NSImage.alloc().initWithData_(data)
        picture.setSize_(img.size)
        self.size = img.size
        self.move(x, y)
        self.view.setImage_(picture)
        if not self.visible:
            self.window.orderFrontRegardless()
            self.visible = True

    def move(self, x, y):
        top = main_size()[1]  # AppKit counts from the bottom of the main screen
        self.window.setFrame_display_(((x, top - y - self.size[1]), self.size), True)

    def hide(self):
        if self.visible:
            self.window.orderOut_(None)
            self.visible = False


def pump():
    """Let macOS deliver events to our windows."""
    app = AppKit.NSApplication.sharedApplication()
    while True:
        e = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
            AppKit.NSEventMaskAny, AppKit.NSDate.distantPast(), AppKit.NSDefaultRunLoopMode, True)
        if e is None:
            return
        app.sendEvent_(e)


def main_size():
    """Width and height of the main monitor."""
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return round(b.size.width), round(b.size.height)


def top_inset():
    """Anchor cleanly below a MacBook notch when present, else use TOP."""
    try:
        screen = AppKit.NSScreen.mainScreen()
        if screen and hasattr(screen, "safeAreaInsets"):
            top = round(screen.safeAreaInsets().top)
            if top > 0:
                return top + 4
    except Exception:
        pass
    return TOP


def focused_rect():
    """(left, top, right, bottom) of the focused UI element on macOS, or None."""
    try:
        app = _ask(AX.AXUIElementCreateSystemWide(), "AXFocusedApplication")
        el = _ask(app, "AXFocusedUIElement") if app is not None else None
        if el is None:
            return None
        pos = _ask(el, "AXPosition")
        size = _ask(el, "AXSize")
        if pos is None or size is None:
            return None
        ok_p, pt = AX.AXValueGetValue(pos, AX.kAXValueCGPointType, None)
        ok_s, sz = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
        if not (ok_p and ok_s):
            return None
        if sz.width < 12 or sz.height < 12 or sz.width > 1800 or sz.height > 900:
            return None
        return round(pt.x), round(pt.y), round(pt.x + sz.width), round(pt.y + sz.height)
    except Exception:
        return None


def clipboard_get():
    """Current plain-text clipboard contents, or None."""
    try:
        pb = AppKit.NSPasteboard.generalPasteboard()
        val = pb.stringForType_(AppKit.NSPasteboardTypeString)
        return str(val) if val is not None else None
    except Exception:
        return None


def clipboard_set(text):
    """Put plain text on the macOS clipboard. Returns True on success."""
    try:
        pb = AppKit.NSPasteboard.generalPasteboard()
        pb.clearContents()
        return bool(pb.setString_forType_(str(text), AppKit.NSPasteboardTypeString))
    except Exception:
        return False
