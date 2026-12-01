"""Service layer.

Importing any service configures UTF-8 console output first: these modules
log with emoji, and the default Windows console codepage (cp1252) raises
UnicodeEncodeError on the first such print, taking the process down. Running
through app.py happened to be safe because config.py did this earlier, but
importing a service directly — a test, a script, a REPL — was not.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import console_utf8  # noqa: E402,F401  (configures stdout encoding on import)
