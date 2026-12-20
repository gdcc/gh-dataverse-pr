"""The machine-readable contract: what `--json` promises to programs that drive gh dataverse-pr.

docs/contract.md is the specification. Anything not written there may change in any release; what
is written there only changes with a new CONTRACT number. Add a field: same number. Remove or
rename a field, a reason or an exit code, or change a meaning: CONTRACT + 1.
"""
from __future__ import annotations

import json
import os
import sys
from typing import IO, Optional

CONTRACT = 3

# Exit codes
EXIT_OK = 0
EXIT_FAILED = 1  # the command ran and failed; the JSON says why
EXIT_USAGE = 2  # argparse's own code for bad arguments
EXIT_INTERRUPTED = 130

# Why `up` (or another command) failed. The only values `reason` takes.
REASONS = {
    "images_expired": "CI built images for this commit, but they have expired.",
    "no_artifact": "CI didn't save images for this commit (it failed, or skipped the step).",
    "ci_not_run": "CI hasn't run on this commit.",
    "ci_building": "CI is still building this commit.",
    "ci_needs_approval": "CI is waiting for a maintainer to approve it.",
    "artifact_forbidden": "GitHub refused to download CI's artifact with this token.",
    "not_found": "No such pull request or branch.",
    "no_stack": "The target has no stack on this machine.",
    "not_finished": "The target's stack never finished starting, so down has nothing to stop.",
    "needs_confirmation": "delete wasn't confirmed (--json needs --yes).",
    "leftover_stack": "This target has a stack left over from a run that didn't finish.",
    "no_ci_settings": "The commit is older than CI's stack setup, and using the base branch's settings wasn't agreed (--base-settings).",
    "stack_exists": "up --build-locally was given a target that already has a stack.",
    "not_isolated": "A compose file shares part of the machine with other stacks, so its stack runs alone.",
    "other_build_running": "Another target is building its images on this machine; one build runs at a time.",
    "ports_busy": "A port the stack needs is taken.",
    "other_stack_up": "Another stack is running: one runs at a time (down it, or --beside in an emergency).",
    "docker_unavailable": "Docker or Docker Compose can't be used.",
    "machine_not_ready": "The machine's checks failed (see the human output).",
    "cannot_build": "There are no CI images and this machine can't build locally.",
    "build_failed": "The local build failed.",
    "timeout": "Dataverse didn't answer in time.",
    "bootstrap_failed": "Dataverse started, but bootstrapping it failed.",
    "interrupted": "Stopped by a signal or Ctrl-C.",
    "error": "Anything else. The message says what.",
}

# NoArtifact's reasons -> contract reasons
NO_ARTIFACT_REASONS = {
    "expired": "images_expired",
    "not-produced": "no_artifact",
    "no-runs": "ci_not_run",
    "building": "ci_building",
    "needs-approval": "ci_needs_approval",
}


class JsonOut:
    """In --json mode, stdout carries exactly one JSON object and nothing else.

    Everything human (our own messages, and the output of docker compose, Maven and other programs
    we start) already goes, or is moved, to stderr: file descriptor 1 is pointed at stderr for the
    whole process, and the JSON is written to a private copy of the real stdout.
    """

    def __init__(self) -> None:
        self._out: Optional[IO[str]] = None

    def activate(self) -> None:
        sys.stdout.flush()
        saved = os.dup(1)
        os.dup2(2, 1)
        self._out = os.fdopen(saved, "w", encoding="utf-8")
        sys.stdout = sys.stderr

    @property
    def active(self) -> bool:
        return self._out is not None

    def emit(self, obj: dict) -> None:
        if self._out is None:
            return
        self._out.write(json.dumps({"contract": CONTRACT, **obj}, indent=2) + "\n")
        self._out.flush()


def failure(target, reason: str, message: str, hint: str = "") -> dict:
    if reason not in REASONS:
        reason = "error"
    result = {"ok": False, "target": target, "reason": reason, "message": message}
    if hint:
        result["hint"] = hint
    return result
