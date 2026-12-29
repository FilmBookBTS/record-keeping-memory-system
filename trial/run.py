"""run.py FILE ARGUMENT…: runs a test file. On Windows with Git's own bash and sh (Python would start the bash of WSL first),
and with the line ends of Unix in the files that the tests write. A throwaway file of a trial, not a part of rk-guard."""
import os
import pathlib
import runpy
import subprocess
import sys

if os.name == "nt":
    GIT = r"C:\Program Files\Git\bin"
    start, write = subprocess.Popen.__init__, pathlib.Path.write_text

    def init(self, args, *more, **kw):
        if isinstance(args, (list, tuple)) and args and args[0] in ("bash", "sh"):
            args = [os.path.join(GIT, args[0] + ".exe"), *args[1:]]
        return start(self, args, *more, **kw)

    def write_text(self, data, encoding=None, errors=None, newline=None):
        return write(self, data, encoding, errors, "" if newline is None else newline)

    subprocess.Popen.__init__ = init
    pathlib.Path.write_text = write_text

sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[0])))
runpy.run_path(sys.argv[0], run_name="__main__")
