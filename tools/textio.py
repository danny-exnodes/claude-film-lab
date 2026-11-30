#!/usr/bin/env python3
"""Console text helpers shared by the lab's CLIs (standard library only).

utf8_stdio(): a Windows console or pipe is cp1252 by default; printing an arrow (→), a Vietnamese file name or an
author's name there raises UnicodeEncodeError and the tool dies half way through its output (issue #103:
`drive_sync.py plan` on the lab PC). Call it first thing in main(): stdout and stderr then write UTF-8, and a
character the stream still cannot take is written as a backslash escape instead of crashing.
"""
import sys


def utf8_stdio(streams=None):
    """Reconfigure stdout/stderr (or the given streams) to UTF-8 with errors="backslashreplace".

    Streams without reconfigure() (a StringIO under a test's redirect_stdout) or already detached are left alone."""
    for stream in streams if streams is not None else (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
