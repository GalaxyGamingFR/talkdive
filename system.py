"""The part of Jarvis that is different on each system."""
import sys

if sys.platform == "darwin":
    from on_mac import *
else:
    from on_windows import *
