"""Whether a voice call is going on: is Discord (or another call app) using a microphone right now?"""
import threading, time
import system

APPS = ("discord", "zoom", "ms-teams", "msteams", "microsoft teams", "teams", "whatsapp")
class Watch:
    """Looks once a second, in the background, for as long as a Jarvis session lasts."""

    def __init__(self, log):
        self.on, self.log, self.end = False, log, threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        system.start_thread()
        try:
            while not self.end.is_set():
                self.on = any(n.startswith(APPS) for n in system.mic_users())
                self.end.wait(1)
        except Exception as e:
            self.log(f"cannot tell whether there is a call: {type(e).__name__} {e}")

    def stop(self):
        self.end.set()


if __name__ == "__main__":
    t = time.time()
    print(system.mic_users(), f"{time.time() - t:.2f} s")
