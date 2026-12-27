"""Local eyes: find words that appear later, and notice a change. Shows a small window, does not touch the mouse."""
import ctypes, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ctypes.windll.shcore.SetProcessDpiAwareness(2)

if "window" in sys.argv:
    import tkinter as tk
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.geometry("360x160+300+500")
    c = tk.Canvas(root, width=360, height=160, bg="#3b3b3b", highlightthickness=0)
    c.pack()
    c.create_text(180, 40, text="Singleplayer Walrus", fill="white", font=("Segoe UI", 14))
    root.after(1500, lambda: c.create_text(180, 110, text="Zebra Lantern", fill="white", font=("Segoe UI", 14)))
    root.after(5000, lambda: c.configure(bg="#ffffff"))
    root.after(7500, root.destroy)
    root.mainloop()
    sys.exit()

import subprocess, pc, tools
pc.see()
subprocess.Popen([sys.executable, __file__, "window"])
t = time.time()
k = pc.state()["shot"]["scale"]
near = {"x": 480 / k, "y": 580 / k}  # the words may also be elsewhere on the screen
since = lambda: f"{time.time() - t:.2f} s"
print("walrus at", tools.locate({"do": "click_text", "text": "Singleplayer Walrus", **near}, 4), "expected (480, 540)", since())
print("zebra at", tools.locate({"do": "click_text", "text": "zebra lantern", **near}, 4), "expected (480, 610)", since())
try:
    tools.locate({"do": "click_text", "text": "Quartz Umbrella"}, 0.5)
    print("FOUND SOMETHING THAT IS NOT THERE")
except ValueError as e:
    print("ok:", e)
out, err = tools.computer([{"do": "wait_change", "amount": 6, "x": 300 / k, "y": 500 / k, "to_x": 660 / k, "to_y": 660 / k}])
print("change seen after", since(), "(happens at about 5 s plus start-up), error =", err, [c.get("text", "image")[:60] for c in out])
