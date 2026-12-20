"""Which host ports a stack publishes, so that several stacks can run side by side.

The first stack keeps the compose file's own ports (8080, 5432, 8983...). Each further one moves all of
them by the same step, 10000: the second answers on 18080, the third on 28080. A stack keeps its step
from its first claim to `down`, so its URL doesn't change while it's up.
"""
from __future__ import annotations

from typing import Callable, Iterable

STEP = 10000
MAX_PORT = 65535

Port = tuple[str, int, str, int]  # (service, host port, host ip, container port)


def offsets(ports: list[Port]) -> list[int]:
    """Every offset these ports can move by and still be valid port numbers, smallest first."""
    highest = max((p[1] for p in ports), default=0)
    return [k * STEP for k in range((MAX_PORT - highest) // STEP + 1)]


def shifted(ports: list[Port], offset: int) -> list[Port]:
    return [(svc, port + offset, ip, target) for svc, port, ip, target in ports]


def find_offset(ports: list[Port], claimed: Iterable[int], in_use: Callable[[int, str], bool],
                prefer: int | None = None) -> int | None:
    """The first offset at which no port is claimed by another stack or held by another program.
    prefer, if given, is tried first: the offset the stack already has. None if there's no such offset."""
    claimed = set(claimed)
    candidates = offsets(ports)
    if prefer is not None and prefer in candidates:
        candidates.remove(prefer)
        candidates.insert(0, prefer)
    for offset in candidates:
        moved = shifted(ports, offset)
        if not any(port in claimed for _, port, _, _ in moved) and \
                not any(in_use(port, ip) for _, port, ip, _ in moved):
            return offset
    return None
