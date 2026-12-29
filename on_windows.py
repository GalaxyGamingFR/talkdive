"""Everything Jarvis needs from Windows itself. on_mac.py does the same jobs, with the same names, on a Mac."""
import asyncio, ctypes, json, os, shutil, subprocess, time, winsound
from ctypes import POINTER, c_int, c_uint, c_void_p, wintypes
import comtypes
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

NO_WINDOW = 0x08000000
FONT, BOLD = "segoeui.ttf", "segoeuib.ttf"
CLAUDE = shutil.which("claude") or "~/.local/bin/claude.exe"
T3 = ["cmd", "/c", os.path.expanduser(r"~\.t3\bin\t3.cmd")]
TOP = 6           # how far from the top of the screen the orb sits
ALIASES = {"t3": "t3 code (beta)", "t3 code": "t3 code (beta)", "files": "file explorer"}

user32 = ctypes.WinDLL("user32")
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetAsyncKeyState.restype = ctypes.c_short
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


def start_process():
    """Once per program: count in real pixels."""
    ctypes.windll.shcore.SetProcessDpiAwareness(2)


def start_thread():
    comtypes.CoInitialize()


def only_one(name):
    """False if this program is already running."""
    only_one.handle = kernel32.CreateMutexW(None, False, name)
    return ctypes.get_last_error() != 183


def permissions():
    """Windows needs none."""


def last_input():
    li = LASTINPUT(ctypes.sizeof(LASTINPUT))
    user32.GetLastInputInfo(ctypes.byref(li))
    return li.time


def idle_ms(ours):
    """Milliseconds since the user last touched the mouse or keyboard; our own input, last at `ours`, does not count."""
    last = last_input()
    if 0 <= last - ours < 80:
        return 1 << 30
    return (kernel32.GetTickCount() - last) & 0xFFFFFFFF


def send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        raise SystemExit("Windows blocked the input (the window may be running as administrator).")


def _mouse(flags, data=0):
    return INPUT(0, INPUT.U(mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)))


def _vk(code, up=False):
    ext = 1 if code in (0x5B, *range(0x21, 0x29), 0x2D, 0x2E) or code >= 0xA6 and code <= 0xB7 else 0
    return INPUT(1, INPUT.U(ki=KEYBDINPUT(code, user32.MapVirtualKeyW(code, 0), ext | (2 if up else 0), 0, 0)))


def click_events(kind, count=1):
    """(press, release) of a mouse button. count is 2 for the second click of a double click."""
    down, up = (0x08, 0x10) if kind == "right" else (0x02, 0x04)
    return [_mouse(down)], [_mouse(up)]


def wheel_events(n):
    return [_mouse(0x0800, n * 120)]


def char_events(ch):
    if ch == "\n":
        return [_vk(0x0D), _vk(0x0D, True)]
    raw, out = ch.encode("utf-16-le"), []
    for i in range(0, len(raw), 2):
        u = int.from_bytes(raw[i:i + 2], "little")
        out += [INPUT(1, INPUT.U(ki=KEYBDINPUT(0, u, flags, 0, 0))) for flags in (4, 6)]
    return out


def key_events(names):
    """(presses, releases) for a combination such as ["ctrl", "l"]. ValueError names a key it does not know."""
    codes = []
    for name in names:
        code = KEYS.get(name) or (ord(name.upper()) if len(name) == 1 and name.isalnum() else None)
        if not code:
            raise ValueError(name)
        codes.append(code)
    return [_vk(c) for c in codes], [_vk(c, True) for c in reversed(codes)]


def cursor():
    at = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(at))
    return at.x, at.y


def set_cursor(x, y):
    user32.SetCursorPos(x, y)


def esc_down():
    return bool(user32.GetAsyncKeyState(0x1B) & 0x8000)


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


def front_monitor():
    return rect(user32.MonitorFromWindow(user32.GetForegroundWindow(), 2))


def grab(where):
    """Picture of that rectangle of the desktop, one pixel per coordinate."""
    from PIL import ImageGrab
    return ImageGrab.grab(where, all_screens=True)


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


def is_app(pid, name):
    """Apps run under other names than the Start menu gives them, so there is no telling: None."""


def raise_window(window):
    """Bring it to the front. Returns whether that worked."""
    hwnd = wintypes.HWND(window)
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    send(_vk(0xE8), _vk(0xE8, True))  # unassigned key: lets Windows accept the focus change
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.3)
    return user32.GetForegroundWindow() == window


def apps():
    """{name in lower case: (name, what launch() takes)}"""
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                         capture_output=True, creationflags=NO_WINDOW, timeout=30).stdout.decode("utf-8", "replace")
    return {a["Name"].lower(): (a["Name"], a["AppID"]) for a in json.loads(out)}


def launch(app):
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app], creationflags=NO_WINDOW)


def open_link(address):
    os.startfile(address)


def beep():
    try:
        winsound.PlaySound(r"C:\Windows\Media\Windows Navigation Start.wav", winsound.SND_FILENAME | winsound.SND_ASYNC)
    except RuntimeError:
        pass


def plain_voice(text, stopped):
    """The voice that comes with Windows."""
    import comtypes.client
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    voice.Rate = 2
    voice.Speak(text, 1)  # async, so that "stop" can cut it off
    while not voice.WaitUntilDone(100):
        if stopped():
            voice.Speak("", 3)
            break


# ---- microphones

gap = lambda n: COMMETHOD([], HRESULT, f"unused{n}")


class Control(IUnknown):  # IAudioSessionControl2
    _iid_ = GUID("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
    _methods_ = [COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(c_int), "state")), *map(gap, range(10)),
                 COMMETHOD([], HRESULT, "GetProcessId", (["out"], POINTER(wintypes.DWORD), "pid"))]


class Sessions(IUnknown):  # IAudioSessionEnumerator
    _iid_ = GUID("{E2F5BB11-0570-40CA-ACDD-3AA01277DEE8}")
    _methods_ = [COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(c_int), "n")),
                 COMMETHOD([], HRESULT, "GetSession", (["in"], c_int, "i"), (["out"], POINTER(POINTER(IUnknown)), "s"))]


class Manager(IUnknown):  # IAudioSessionManager2
    _iid_ = GUID("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
    _methods_ = [gap(0), gap(1), COMMETHOD([], HRESULT, "GetSessionEnumerator", (["out"], POINTER(POINTER(Sessions)), "e"))]


class Device(IUnknown):  # IMMDevice
    _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
    _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID), "iid"), (["in"], c_uint, "ctx"),
                           (["in"], c_void_p, "p"), (["out"], POINTER(POINTER(IUnknown)), "o"))]


class Devices(IUnknown):  # IMMDeviceCollection
    _iid_ = GUID("{0BD7A1BE-7A1A-44DB-8397-CC5392387B5E}")
    _methods_ = [COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(c_uint), "n")),
                 COMMETHOD([], HRESULT, "Item", (["in"], c_uint, "i"), (["out"], POINTER(POINTER(Device)), "d"))]


class Enumerator(IUnknown):  # IMMDeviceEnumerator
    _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _methods_ = [COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], c_int, "flow"), (["in"], c_uint, "mask"),
                           (["out"], POINTER(POINTER(Devices)), "c"))]


def mic_users():
    """Names of the programs that are using a microphone right now."""
    en = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), Enumerator, comtypes.CLSCTX_ALL)
    devices, names = en.EnumAudioEndpoints(1, 1), set()  # microphones that are switched on
    for i in range(devices.GetCount()):
        try:
            found = devices.Item(i).Activate(Manager._iid_, 23, None).QueryInterface(Manager).GetSessionEnumerator()
            for j in range(found.GetCount()):
                c = found.GetSession(j).QueryInterface(Control)
                if c.GetState() == 1:
                    names.add(process_name(c.GetProcessId()))
        except (OSError, comtypes.COMError):  # it just went away
            continue
    return names


def camera_users():
    """Names of programs currently holding a webcam on Windows (via ConsentStore registry)."""
    import winreg
    active = set()
    root = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"

    def scan(subpath):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subpath) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    name = winreg.EnumKey(key, i)
                    if name == "NonPackaged":
                        scan(subpath + "\\" + name)
                        continue
                    try:
                        with winreg.OpenKey(key, name) as sub:
                            start, _ = winreg.QueryValueEx(sub, "LastUsedTimeStart")
                            stop, _ = winreg.QueryValueEx(sub, "LastUsedTimeStop")
                            if start and stop == 0:
                                active.add(name.split("#")[-1].lower())
                    except OSError:
                        continue
        except OSError:
            pass

    scan(root)
    return active


def mics():
    """Changes when a microphone is plugged in or out."""
    return ctypes.windll.winmm.waveInGetNumDevs()


def extra_mics():
    """Whether to listen to the other microphones too, not only the default one."""
    return True


def mute(on):
    """Hold F24, which Discord can use as push to mute."""
    _key(0x87, not on)


# ---- reading words

_engine = None


def _ocr(img):
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
    global _engine
    _engine = _engine or OcrEngine.try_create_from_user_profile_languages()
    if _engine is None:
        raise ValueError("Windows has no text recognition installed for this language")
    writer = DataWriter()
    writer.write_bytes(img.convert("RGBA").tobytes("raw", "BGRA"))
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, img.width, img.height)

    async def go():
        return await _engine.recognize_async(bitmap)
    return asyncio.run(go())


def words(img):
    """[[(word, left, top, right, bottom), ...] per line], in pixels of img."""
    lines = []
    for line in _ocr(img).lines:
        row = []
        for w in line.words:
            r = w.bounding_rect
            row.append((w.text, r.x, r.y, r.x + r.width, r.y + r.height))
        lines.append(row)
    return lines


# ---- dictating into T3 Code

DICTATION = (0x11, 0x10, 0x44)  # Ctrl+Shift+D: start or stop
SEND = (0x0D,)                  # Enter
TO_END = (0x11, 0x23)           # Ctrl+End
BACKSPACE = (0x08,)


def is_recording():
    """Whether T3 Code is listening: DictationMute.exe holds F24 while it does."""
    return user32.GetAsyncKeyState(0x87) < 0


def find_window(exe_prefix):
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if process_name(pid.value).startswith(exe_prefix.lower()):
                found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    return found[0] if found else None


def _key(vk, up=False):
    user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0), 2 if up else 0, 0)


def press(keys, exe_prefix="T3 Code"):
    """Focus T3 Code and tap the keys. Never types into another window."""
    hwnd = find_window(exe_prefix)
    if not hwnd:
        return "window not found"
    if user32.GetForegroundWindow() != hwnd:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        _key(0xE8); _key(0xE8, True)  # unassigned key: lets Windows accept the focus change
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.25)
        if user32.GetForegroundWindow() != hwnd:
            return "Windows refused to focus the window"
    for vk in keys:
        _key(vk)
    time.sleep(0.05)
    for vk in reversed(keys):
        _key(vk, True)
    return None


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


# ---- windows that show pictures (used by overlay.py)

class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("w", wintypes.LONG), ("h", wintypes.LONG), ("planes", wintypes.WORD),
                ("bits", wintypes.WORD), ("comp", wintypes.DWORD), ("image", wintypes.DWORD), ("xp", wintypes.LONG),
                ("yp", wintypes.LONG), ("used", wintypes.DWORD), ("important", wintypes.DWORD)]


class BLEND(ctypes.Structure):
    _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_byte)]


class Layer:
    """A borderless window with real transparency."""

    def __init__(self):
        self.u, self.g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        self.u.CreateWindowExW.restype = wintypes.HWND
        self.u.GetDC.restype = self.g.CreateCompatibleDC.restype = wintypes.HDC
        self.g.CreateDIBSection.restype = wintypes.HBITMAP
        self.g.SelectObject.restype = wintypes.HGDIOBJ
        # layered, click-through, no taskbar button, never activated, on top
        self.hwnd = wintypes.HWND(self.u.CreateWindowExW(0x80000 | 0x20 | 0x80 | 0x08000000 | 8, "Static", None,
                                                         0x80000000, 0, 0, 1, 1, None, None, None, None))
        if not os.environ.get("JARVIS_SHOW_IN_SCREENSHOTS"):
            self.u.SetWindowDisplayAffinity(self.hwnd, 0x11)
        self.visible = False

    def paint(self, img, x, y):
        import numpy as np
        a = np.asarray(img, "u2")
        px = np.empty_like(a)
        for to, frm in ((0, 2), (1, 1), (2, 0)):
            px[..., to] = a[..., frm] * a[..., 3] // 255
        px[..., 3] = a[..., 3]
        data = px.astype("u1").tobytes()
        h, w = a.shape[:2]
        screen = wintypes.HDC(self.u.GetDC(None))
        dc = wintypes.HDC(self.g.CreateCompatibleDC(screen))
        bits, head = ctypes.c_void_p(), BITMAPINFOHEADER(40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bmp = wintypes.HBITMAP(self.g.CreateDIBSection(dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0))
        ctypes.memmove(bits, data, len(data))
        old = wintypes.HGDIOBJ(self.g.SelectObject(dc, bmp))
        self.u.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(wintypes.POINT(x, y)),
                                   ctypes.byref(wintypes.SIZE(w, h)), dc, ctypes.byref(wintypes.POINT(0, 0)), 0,
                                   ctypes.byref(BLEND(0, 0, 255, 1)), 2)
        self.g.SelectObject(dc, old)
        self.g.DeleteObject(bmp)
        self.g.DeleteDC(dc)
        self.u.ReleaseDC(None, screen)
        if not self.visible:
            self.u.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x53)  # show on top, not activated
            self.visible = True

    def move(self, x, y):
        self.u.SetWindowPos(self.hwnd, wintypes.HWND(-1), x, y, 0, 0, 0x11)

    def hide(self):
        if self.visible:
            self.u.ShowWindow(self.hwnd, 0)
            self.visible = False


def pump():
    """Let Windows deliver messages to our windows."""
    msg = wintypes.MSG()
    while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
        user32.DispatchMessageW(ctypes.byref(msg))


def main_size():
    """Width and height of the main monitor."""
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def top_inset():
    return TOP


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]


def focused_rect():
    """(left, top, right, bottom) of the focused control on Windows, or None."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        tid = user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None)
        info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
        if not user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return None
        target = info.hwndFocus or info.hwndCaret
        if not target:
            return None
        r = wintypes.RECT()
        if not user32.GetWindowRect(wintypes.HWND(target), ctypes.byref(r)):
            return None
        w, h = r.right - r.left, r.bottom - r.top
        if w < 12 or h < 12 or w > 1800 or h > 900:
            return None
        return r.left, r.top, r.right, r.bottom
    except Exception:
        return None


kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]


def clipboard_get():
    """Current plain-text clipboard contents, or None if unavailable or non-text."""
    if not user32.OpenClipboard(None):
        return None
    try:
        h = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return None
        ptr = kernel32.GlobalLock(wintypes.HGLOBAL(h))
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(wintypes.HGLOBAL(h))
    finally:
        user32.CloseClipboard()


def clipboard_set(text):
    """Put plain text on the Windows clipboard. Returns True on success."""
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        data = (str(text) + "\x00").encode("utf-16-le")
        h = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        if not h:
            return False
        ptr = kernel32.GlobalLock(wintypes.HGLOBAL(h))
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(wintypes.HGLOBAL(h))
        return bool(user32.SetClipboardData(13, h))
    finally:
        user32.CloseClipboard()
