"""Checks Jarvis's voice without playing anything: ElevenLabs, a dead connection, "stop", and Kokoro as the backup.
Uses about 100 of the month's characters."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, sounddevice as sd
import speech

played, logged = [], []
speech.log = logged.append


class Out:
    def __init__(self, samplerate, **_):
        self.rate = samplerate
    start = stop = abort = close = lambda self: None

    def write(self, x):
        if not played:
            self.__class__.first = time.time()
        played.append(x.copy())
        time.sleep(len(x) / self.rate)


sd.OutputStream = Out
bad = 0


def check(name, text, good, **more):
    global bad
    played.clear()
    logged.clear()
    t = time.time()
    speech.say(text, **more)
    x = np.concatenate(played) if played else np.zeros((1, 1))
    ok = good(x)
    bad += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}: first sound {Out.first - t if played else 0:.2f} s, {len(x)} samples, "
          f"peak {np.abs(x).max():.2f}, log {logged}", flush=True)


loud = lambda x: len(x) > 12000 and np.abs(x).max() > 0.05
speech.warm()
check("ElevenLabs", "Discord is open.", lambda x: loud(x) and not logged)
check("same connection again", "Done, it's playing.", lambda x: loud(x) and not logged)
if speech._line:
    speech._line.sock.close()
check("dead connection", "Back again.", lambda x: loud(x) and not logged)
end = time.time() + 1
check("stop", "This is a longer sentence that gets cut off.", lambda x: len(x) < 36000, stopped=lambda: time.time() > end)
real, speech.key = speech.key, lambda: "wrong"
check("refused key", "Kokoro here.", lambda x: loud(x) and "401" in logged[0])
check("and not asked again", "Still Kokoro.", lambda x: loud(x) and not logged)
speech.key, speech._skip_until, speech._line = real, 0, None


def offline():
    raise OSError("no internet")


speech.connect = offline
check("offline", "Still talking.", lambda x: loud(x) and "no internet" in logged[0])
sys.exit(bad)
