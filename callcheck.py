"""Whether a voice/video call or recording is going on right now.

Checks active microphone users (call apps, browsers in a meeting, recorders) and active cameras so
Jarvis unmutes promptly during calls and stays quiet during meetings or screen shares.
"""
import threading, time
import system

APPS = (
    "discord", "zoom", "ms-teams", "msteams", "microsoft teams", "teams", "whatsapp",
    "facetime", "slack", "skype", "webex", "telegram", "signal", "loom", "obs",
)
BROWSERS = (
    "chrome", "google chrome", "msedge", "microsoft edge", "firefox", "brave",
    "arc", "safari", "opera", "vivaldi", "zen",
)


def is_call_active(mic_names=None, cam_names=None):
    """True if a call app, browser mic, or webcam is currently in use."""
    mics = set(system.mic_users() if mic_names is None else mic_names)
    if any(n.startswith(APPS) or n.startswith(BROWSERS) for n in mics):
        return True
    cams = set(system.camera_users() if cam_names is None else cam_names)
    return bool(cams)


class Watch:
    """Looks once a second, in the background, for as long as a Jarvis session lasts."""

    def __init__(self, log):
        self.on, self.log, self.end = False, log, threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        system.start_thread()
        try:
            while not self.end.is_set():
                self.on = is_call_active()
                self.end.wait(1)
        except Exception as e:
            self.log(f"cannot tell whether there is a call: {type(e).__name__} {e}")

    def stop(self):
        self.end.set()


if __name__ == "__main__":
    t = time.time()
    print("mics:", system.mic_users(), "cams:", system.camera_users(), f"call={is_call_active()}", f"{time.time() - t:.2f} s")
