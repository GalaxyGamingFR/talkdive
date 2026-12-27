"""Whether a voice call is going on: is Discord (or another call app) using a microphone right now?"""
import ctypes, threading, time
from ctypes import POINTER, c_int, c_uint, c_void_p, wintypes
import comtypes
import pc
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

APPS = ("discord", "zoom", "ms-teams", "teams", "whatsapp")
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


def users():
    """Names of the programs that are using a microphone right now."""
    en = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), Enumerator, comtypes.CLSCTX_ALL)
    devices, names = en.EnumAudioEndpoints(1, 1), set()  # microphones that are switched on
    for i in range(devices.GetCount()):
        try:
            found = devices.Item(i).Activate(Manager._iid_, 23, None).QueryInterface(Manager).GetSessionEnumerator()
            for j in range(found.GetCount()):
                c = found.GetSession(j).QueryInterface(Control)
                if c.GetState() == 1:
                    names.add(pc.process_name(c.GetProcessId()))
        except (OSError, comtypes.COMError):  # it just went away
            continue
    return names


class Watch:
    """Looks once a second, in the background, for as long as a Jarvis session lasts."""

    def __init__(self, log):
        self.on, self.log, self.end = False, log, threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        comtypes.CoInitialize()
        try:
            while not self.end.is_set():
                self.on = any(n.startswith(APPS) for n in users())
                self.end.wait(1)
        except Exception as e:
            self.log(f"cannot tell whether there is a call: {type(e).__name__} {e}")

    def stop(self):
        self.end.set()


if __name__ == "__main__":
    t = time.time()
    print(users(), f"{time.time() - t:.2f} s")
