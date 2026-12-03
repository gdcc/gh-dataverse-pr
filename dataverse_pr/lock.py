"""A lock across every gh dataverse-pr command on this machine, held for seconds, not minutes.

`up` takes it to check for other PRs and claim its ports, writing the claim into its state file
before any slow work starts, and again just before it starts the stack. `down` takes it to delete a
PR's state, which releases its claim. Two `up`s started together can't both claim the same ports.

The lock file lives in the state directory, which `down` deletes once no PR is left, so a waiting
command may end up holding a lock on a file that's no longer there. After locking, it checks the
path still names the file it locked, and starts over if not.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .util import DvprError, detail

LOCK_NAME = ".lock"
TIMEOUT = 120  # seconds
NOTE_AFTER = 2  # seconds of waiting before saying so

try:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)

except ImportError:  # Windows
    import msvcrt

    def _try_lock(fd: int) -> bool:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@contextmanager
def held(root: Path, timeout: float = TIMEOUT) -> Iterator[None]:
    root.mkdir(parents=True, exist_ok=True)
    path = root / LOCK_NAME
    started = time.monotonic()
    noted = False
    while True:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        if _try_lock(fd):
            # Still the lock file at that path? `down` may have deleted it while we waited.
            try:
                same = os.stat(path).st_ino == os.fstat(fd).st_ino
            except FileNotFoundError:
                same = False
            if same:
                break
            _unlock(fd)
        os.close(fd)
        if time.monotonic() - started > timeout:
            raise DvprError("Another gh dataverse-pr command is busy and didn't finish in time.",
                            hint="Wait for it, then try again.")
        if not noted and time.monotonic() - started > NOTE_AFTER:
            detail("waiting for another gh dataverse-pr command...")
            noted = True
        time.sleep(0.2)
    try:
        yield
    finally:
        _unlock(fd)
        os.close(fd)


def remove_root_if_empty(root: Path) -> None:
    """Delete the state directory and its lock file once no PR is left. Call with the lock held."""
    try:
        entries = [p.name for p in root.iterdir()]
    except FileNotFoundError:
        return
    if entries and entries != [LOCK_NAME]:
        return
    try:
        (root / LOCK_NAME).unlink()
        root.rmdir()
    except OSError:
        pass
