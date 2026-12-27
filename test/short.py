"""Short follow-ups with no wake phrase, in three voices and at two speeds. "Stop" has to work."""
import os, subprocess, sys, tempfile, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import HeyClaude as H, Jarvis as J, overlay
overlay.show = lambda *a: None
WORDS = ["Stop.", "Yes.", "No.", "Cancel.", "Do it.", "Go back."]
VOICES = ["Microsoft David", "Microsoft Zira", "Microsoft Mark"]
d = tempfile.mkdtemp()
ps = "$v=New-Object -ComObject SAPI.SpVoice; $all=@($v.GetVoices());"
for a, name in enumerate(VOICES):
    ps += f"$v.Voice=($all | Where-Object {{$_.GetDescription() -like '{name}*'}} | Select-Object -First 1);"
    for r in (0, 4):
        for w, word in enumerate(WORDS):
            ps += (f"$f=New-Object -ComObject SAPI.SpFileStream; $f.Format.Type=18; $f.Open('{d}\\{w}-{a}-{r}.wav',3);"
                   f"$v.AudioOutputStream=$f; $v.Rate={r}; [void]$v.Speak('{word}'); $f.Close();")
subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
ears, rng = J.Ears(H.Detector.load), np.random.default_rng(1)
for w, word in enumerate(WORDS):
    got = []
    for a in range(len(VOICES)):
        for r in (0, 4):
            with wave.open(f"{d}\\{w}-{a}-{r}.wav") as f:
                x = np.frombuffer(f.readframes(f.getnframes()), "<i2") / 32768 * 0.3
            loud = np.flatnonzero(abs(x) > 0.003)
            x = np.r_[np.zeros(H.BLOCK * 5), x[loud[0]:loud[-1]], np.zeros(3 * H.RATE)]
            x = (x + rng.normal(0, 0.0008, len(x))).astype("f4")
            rec, out = J.Recording(ears, x[:H.BLOCK * 6], 0.0008, 2), None
            for i in range(H.BLOCK * 6, len(x) - H.BLOCK, H.BLOCK):
                out = rec.feed(x[i:i + H.BLOCK])
                if out is not None:
                    break
            got.append(out)
    print(f"{word:9} {got}" + (f"  stops: {sum(bool(J.STOP.match(g or '')) for g in got)}/6" if w in (0, 3) else ""))
