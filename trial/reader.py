"""Reads every example text of the shell reader's tests with a folder of this computer, without any shell. Prints how many
there were and how long the slowest took. A throwaway file of a trial, not a part of rk-guard."""
import importlib.util
import os
import sys
import tempfile
import time

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/plugins/rk-guard/"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tests, sh = load("the_tests", root + "tests/test_rk_guard.py"), load("the_reader", root + "hooks/rk_shell.py")
folder, times = tempfile.mkdtemp(), []
for texts in (tests.SHELL_TEXTS, tests.SHELL_VALUES, tests.SHELL_PLAIN):
    for text in texts:
        for top in (None, lambda where: None):
            began = time.monotonic()
            sh.read(text, folder=folder, env={"HOME": folder}, is_dir=os.path.isdir, top=top)
            times.append((time.monotonic() - began, text))
print(sys.platform, len(times), "texts were read, the slowest took", round(max(times)[0] * 1000), "ms:", max(times)[1][:80])
