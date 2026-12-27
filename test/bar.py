"""Shows the orb and some drawings for a few seconds, saves screen.png, and checks that neither takes focus."""
import ctypes, os, sys, time
os.environ["JARVIS_SHOW_IN_SCREENSHOTS"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import overlay, pc
overlay.start()
time.sleep(1.5)
overlay.show("listening", "Open Minecraft for me and then join my server")
overlay.draw([0, 0, 1920, 1080], [
    {"kind": "ring", "x": 420, "y": 420, "text": "This one"}, {"kind": "arrow", "x": 700, "y": 700, "to_x": 480, "to_y": 470},
    {"kind": "box", "x": 1100, "y": 300, "to_x": 1500, "to_y": 520, "color": "green"},
    {"kind": "label", "x": 1300, "y": 640, "text": "$379.99 lowest", "color": "yellow", "size": 34}], 6)
time.sleep(0.8)
own = pc.front()[1] == os.getpid()
pc.see()
overlay.show("done", "")
print("TOOK FOCUS" if own else "focus ok")
