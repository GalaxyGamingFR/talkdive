"""The steps Claude writes as plain lines, such as "> click 640 300".

A tool call only starts once all of it was written, and then costs a second answer. A line runs the moment it ends,
while Claude is still writing the next one. Lines without ">" are what Jarvis says.
"""
import re

NUMBER = r"-?\d+(?:\.\d+)?"
POINT = rf"({NUMBER})[\s,]+({NUMBER})"
# step -> what follows it. Everything is checked here, so that a garbled line is reported and never half done.
SHAPES = {
    **dict.fromkeys(("click", "double_click", "right_click"), (POINT, "x y")),
    "drag": (rf"{POINT}[\s,]+{POINT}", "x y to_x to_y"),
    "scroll": (rf"{POINT}[\s,]+({NUMBER})", "x y amount"),
    "wait_change": (rf"({NUMBER})(?:[\s,]+{POINT}[\s,]+{POINT})?", "amount x y to_x to_y"),
    **dict.fromkeys(("wait", "wait_still", "watch", "monitor"), (rf"({NUMBER})", "amount")),
    **dict.fromkeys(("click_text", "wait_text"), (rf"(.+?)(?:\s+@\s*{POINT})?(?:\s+for\s+({NUMBER})\s*s)?", "text x y amount")),
    **dict.fromkeys(("type", "key", "open", "focus"), (r"(.+)", "text")),
    **dict.fromkeys(("windows", "look", "think"), ("", "")),
}
BARE = re.compile(rf"(?:click|double_click|right_click|drag|scroll)\s+{NUMBER}[\s,]+{NUMBER}[\d\s,.-]*$")


class Bad(ValueError):
    pass


def parse(line):
    """The step on this line, or None if it is something to say. Bad if it was meant as a step but makes no sense."""
    line = line.strip("\r\n")
    if line.lstrip().startswith(">"):
        line = line.lstrip()[1:].lstrip()
    elif not BARE.match(line.strip()):  # it forgot the ">", which with coordinates is no sentence
        return None
    do, _, rest = line.partition(" ")
    do = do.strip().lower()
    if do not in SHAPES:
        raise Bad(f"there is no step {do!r}")
    shape, names = SHAPES[do]
    found = re.fullmatch(shape, rest if do == "type" else rest.strip(), re.S)
    if not found:
        raise Bad(f"{line!r} is not how {do} is written")
    step = {"do": do}
    for name, value in zip(names.split(), found.groups()):
        if value is not None:
            step[name] = value if name == "text" else float(value)
    return step


class Cutter:
    """Cuts text that arrives in pieces into lines."""

    def __init__(self):
        self.rest = ""

    def feed(self, text):
        *whole, self.rest = (self.rest + text).split("\n")
        return [w for w in whole if w.strip()]

    def flush(self):
        rest, self.rest = self.rest, ""
        return [rest] if rest.strip() else []
