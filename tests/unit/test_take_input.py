"""Tests that the programs the app starts do not share the input it listens to."""

import subprocess
import sys

_APP = """
import os, subprocess, sys
from pikaraoke.app import _take_input
own = _take_input()
child = [sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"]
print(subprocess.check_output(child, timeout=10).decode().strip(), os.read(own, 1))
"""


def test_the_launchers_pipe_is_kept_from_programs_the_app_starts():
    app = [sys.executable, "-c", _APP]
    output = subprocess.run(app, input=b"x", capture_output=True, timeout=30).stdout
    assert output.decode().strip().endswith("'' b'x'")
