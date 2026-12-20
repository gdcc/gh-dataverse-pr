"""Unpacking a downloaded tar archive without letting it write outside its destination.

Python 3.12's tarfile filters do this, but the tool supports 3.9: so each member is checked here.
Only regular files and directories are unpacked; links, devices and anything whose path is absolute
or climbs out with .. are refused, and the whole archive with them.
"""
from __future__ import annotations

import os
import shutil
import tarfile
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from .util import DvprError


def _safe_relative(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise DvprError(f"Refusing to unpack {name!r}: its path leaves the destination.")
    return path


def extract(archive: Path, dest: Path, *, keep: Optional[Callable[[str], bool]] = None,
            rename: Optional[Callable[[str], Optional[str]]] = None) -> int:
    """Unpack regular files and directories from archive into dest. keep(name) skips members it says no
    to; rename(name) gives the path to write under dest, or None to skip. Returns the files written."""
    dest = dest.resolve()
    written = 0
    with tarfile.open(archive) as tar:
        for member in tar:
            name = member.name.lstrip("./") if member.name.startswith("./") else member.name
            if keep is not None and not keep(name):
                continue
            target_name = rename(name) if rename is not None else name
            if not target_name:
                continue
            if not (member.isfile() or member.isdir()):
                raise DvprError(f"Refusing to unpack {member.name!r}: only files and directories are expected.")
            rel = _safe_relative(target_name)
            out = dest.joinpath(*rel.parts)
            if dest not in out.resolve().parents and out.resolve() != dest:
                raise DvprError(f"Refusing to unpack {member.name!r}: its path leaves the destination.")
            if member.isdir():
                out.mkdir(parents=True, exist_ok=True)
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            src = tar.extractfile(member)
            with open(out, "wb") as f:
                shutil.copyfileobj(src, f)
            os.chmod(out, 0o755 if member.mode & 0o111 else 0o644)
            written += 1
    return written
