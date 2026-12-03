"""Windows: warn loudly and ask before going on."""
from __future__ import annotations

import sys

from .util import RED, ask, paint

WARNING = """
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
  WARNING: this looks like Windows.

  Dataverse's Docker setup constantly fails and misbehaves on Windows: bind
  mounts, file permissions and line endings in the mounted config files break
  in ways that are hard to diagnose. This tool is only tested on Linux and macOS.
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
"""


def is_windows() -> bool:
    return sys.platform == "win32"


def confirm(*, auto_approve: bool = False) -> bool:
    """On Windows, show the warning and ask (the warning shows even with auto_approve).
    Anywhere else, True without asking."""
    if not is_windows():
        return True
    print(paint(WARNING, RED), file=sys.stderr, flush=True)
    return ask("Are you sure you want to proceed?", auto_approve=auto_approve)
