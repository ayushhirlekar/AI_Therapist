"""Make emoji-bearing log output safe on Windows consoles.

The default Windows console codepage is cp1252, which cannot encode the emoji
used throughout this project's logs. Every such `print` then raises
UnicodeEncodeError and takes the process down — so this runs at import time in
each module that logs, before any output is attempted.
"""

import sys


def force_utf8_stdout():
    for stream_name in ('stdout', 'stderr'):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None:
            try:
                reconfigure(encoding='utf-8', errors='replace')
            except (ValueError, OSError):
                pass


force_utf8_stdout()
