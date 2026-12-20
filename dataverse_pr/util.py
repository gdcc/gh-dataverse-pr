"""Running commands and talking to the person at the terminal."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import Mapping, Sequence, Union


# What a stack runs: a pull request's number, or a branch's name such as "develop"
Key = Union[int, str]


def slug(key: Key) -> str:
    """The key as it goes into Docker names (dvpr-<slug>), which allow only lowercase letters, digits and dashes."""
    if isinstance(key, int):
        return str(key)
    return re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")


def label(key: Key) -> str:
    """How messages name a stack: "PR #12345", or a branch by its name."""
    return f"PR #{key}" if isinstance(key, int) else key


class DvprError(Exception):
    """A failure to report to the person: a message, and optionally what to do about it."""

    def __init__(self, message: str, hint: str = "", code: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code  # one of contract.REASONS, for --json; blank means "error"


def _use_color() -> bool:
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    return sys.stderr.isatty()


GREEN, ORANGE, RED, BOLD, DIM = "32", "38;5;208", "31", "1", "2"


def paint(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _use_color() else text


def say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def step(message: str) -> None:
    """A stage of the work starting."""
    say(paint(f"==> {message}", BOLD))


def ok(message: str) -> None:
    say(f"{paint('✓', GREEN)} {message}")


def warn(message: str) -> None:
    say(f"{paint('!', ORANGE)} {paint(message, ORANGE)}")


def fail(message: str) -> None:
    say(f"{paint('✗', RED)} {paint(message, RED)}")


def detail(message: str) -> None:
    """A secondary line under the one before: a link, a hint."""
    say(f"  {paint(message, DIM)}")


# Set by --json: a program is driving, so nothing waits for an answer; only --auto-approve says yes
NON_INTERACTIVE = False


def ask(question: str, *, auto_approve: bool = False, flag: str = "--auto-approve") -> bool:
    """A yes/no question at the terminal; no is the default. Without a terminal, no.
    With auto_approve (`--auto-approve`), yes without asking, as Terraform's flag does."""
    if auto_approve:
        say(f"{paint(question, BOLD)} [y/N] yes ({flag})")
        return True
    if NON_INTERACTIVE:
        say(f"{question} [y/N] no (--json never asks; pass {flag} for yes)")
        return False
    if not sys.stdin.isatty():
        say(f"{question} [y/N] no (no terminal to answer on)")
        return False
    try:
        answer = input(f"{paint(question, BOLD)} [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def require_programs(*names: str) -> None:
    missing = [n for n in names if shutil.which(n) is None]
    if missing:
        raise DvprError(
            "Missing required program" + ("s: " if len(missing) > 1 else ": ") + ", ".join(missing),
            hint="Install them and make sure they're on your PATH.",
        )


def run(
    cmd: Sequence[str],
    *,
    capture: bool = True,
    check: bool = True,
    env: Mapping[str, str] | None = None,
    stdin: bytes | None = None,
) -> subprocess.CompletedProcess:
    """Run a command. With capture, stdout and stderr come back as bytes; without, they go to the terminal."""
    full_env = None
    if env is not None:
        full_env = dict(os.environ)
        full_env.update(env)
    proc = subprocess.run(
        list(cmd),
        input=stdin,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        env=full_env,
    )
    if check and proc.returncode != 0:
        detail = ""
        if capture and proc.stderr:
            detail = "\n" + proc.stderr.decode(errors="replace").strip()
        raise DvprError(f"Command failed ({proc.returncode}): {' '.join(cmd)}{detail}")
    return proc


def output(cmd: Sequence[str], **kwargs) -> str:
    return run(cmd, **kwargs).stdout.decode().strip()
