"""Runs rk_guard.py for rk_start.sh (REG-065). An old Python must be able to read this file and to say no."""
import sys

if sys.version_info < (3, 8):
    sys.exit(3)  # neither 0 nor 2, so rk_start.sh goes on to the next Python

import os
from importlib.machinery import SourceFileLoader

for stream in filter(None, (sys.stdin, sys.stdout, sys.stderr)):  # Python on Windows takes them for other letters
    stream.reconfigure(encoding="utf-8", errors="backslashreplace" if stream.writable() else stream.errors)
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rk_guard.py")
loader = SourceFileLoader("__main__", path)
try:
    code = loader.get_code("__main__")  # compiled once and kept in __pycache__: that halves the time of every call
except Exception:  # a compiled copy that was cut off, as a full disk can leave one
    code = loader.source_to_code(loader.get_data(path), path)
exec(code, {"__name__": "__main__", "__file__": path})
