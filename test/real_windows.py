"""Steps and orders with the real mouse and keyboard, in a window of its own. Takes the mouse for about ten seconds.

Made for GitHub's Windows machines, so that it never has to run on a PC somebody is using.
"""
import json, os, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if len(sys.argv) > 1:  # the window: writes down what happens to it
    import tkinter as tk
    root = tk.Tk()
    root.title("Test window")
    root.geometry("900x600+40+40")
    seen = {"clicks": [], "typed": "", "top": 0.0, "keys": []}

    def note(**new):
        seen.update(new)
        with open(sys.argv[1] + ".new", "w") as f:
            json.dump(seen, f)
        os.replace(sys.argv[1] + ".new", sys.argv[1])

    for n, word in enumerate(("Settings", "Send", "Friends")):
        tk.Button(root, text=word, font=("Arial", 16), command=lambda w=word: note(clicks=seen["clicks"] + [w])).place(x=40 + n * 200, y=30, width=150, height=50)
    box = tk.Entry(root, font=("Arial", 16))
    box.place(x=40, y=120, width=500, height=40)
    box.bind("<KeyRelease>", lambda e: note(typed=box.get()))
    many = tk.Listbox(root, font=("Arial", 16))
    many.insert("end", *[f"row {n}" for n in range(300)])
    many.place(x=40, y=200, width=800, height=360)
    root.bind_all("<Control-Key>", lambda e: note(keys=seen["keys"] + [e.keysym]))

    def watch():
        if many.yview()[0] != seen["top"]:
            note(top=many.yview()[0])
        root.after(50, watch)
    note()
    watch()
    root.lift()
    root.focus_force()
    root.mainloop()
    sys.exit()

import eyes, lines, orders, overlay, pc, tools
overlay.show = lambda *a: None
pc.start_process()
file = os.path.join(tempfile.mkdtemp(), "seen.json")
window = subprocess.Popen([sys.executable, __file__, file])


def seen():
    with open(file) as f:
        return json.load(f)


def soon(what, seconds=4):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if what(seen()):
                return True
        except (OSError, ValueError):
            pass
        time.sleep(0.05)
    print("saw:", seen())
    pc.grab(pc.monitors()[0]).save("windows-failed.png")
    return False


try:
    assert soon(lambda s: True, 15)
    time.sleep(1)
    assert pc.focus("Test window"), pc.windows()
    # where things are, in pixels of the picture Claude would get
    tools.aim = pc.front()
    img, title = pc.capture()
    assert title == "Test window", title
    full, left, top = pc.screen()
    words = eyes.words(full)
    shot = pc.state()["shot"]

    def place(word):
        (a, b, c, d), = eyes.exact(words, word)
        return (a + c) / 2 / shot["scale"], (b + d) / 2 / shot["scale"]

    x, y = place("Settings")
    work = tools.Work()
    for line in (f"> click {x:.0f} {y:.0f}", "> click_text Friends", f"> click {x:.0f} {y + 90 / shot['scale']:.0f}", "> type lilies & 3 more"):
        assert work.do(lines.parse(line), asked=False), work.notes
    assert soon(lambda s: s["clicks"] == ["Settings", "Friends"] and s["typed"] == "lilies & 3 more")
    print("steps: ok")
    x, y = place("Send")
    assert not work.do(lines.parse(f"> click {x:.0f} {y:.0f}"), asked=False) and "yes" in work.notes[-1]
    time.sleep(0.3)
    assert "Send" not in seen()["clicks"]
    assert tools.Work().do(lines.parse(f"> click {x:.0f} {y:.0f}"), asked=True)
    assert soon(lambda s: s["clicks"][-1] == "Send")
    print("asks before sending: ok")

    def order(said):
        began = time.time()
        assert orders.do(orders.match(said), print), said
        return f"{said!r} took {time.time() - began:.2f} s"

    print(order("click settings"))
    assert soon(lambda s: s["clicks"][-1] == "Settings")
    pc.glide(400, 400)
    print(order("scroll down a lot"))
    assert soon(lambda s: s["top"] > 0.01)
    print(order("again"))
    print(order("select all"))
    assert soon(lambda s: "a" in s["keys"])
    assert not orders.do(orders.match("go back"), print), "only in a browser"
    assert not orders.do(orders.match("click potatoes"), print), "not on the screen, so it is for Claude"
    print("orders: ok")
finally:
    window.kill()
