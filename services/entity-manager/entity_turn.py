"""Arrival-order turns per entity, for request threads of one process.

Two notifications of the same entity can be handled at the same time by different
threads; without a turn the older one may be written last and stay as the current value.
Turns live in this process: they say nothing about another worker or replica.
"""

import threading
from collections import deque
from contextlib import contextmanager
from typing import Deque, Dict, Hashable, Iterator, Optional


class EntityTurns:
    """`with turns.hold(key, timeout=s) as in_turn:` runs one thread at a time per key, first
    come first served.

    With a timeout, a thread that has not got its turn after `timeout` seconds gives up: it
    leaves the queue at once (those behind it wait only for the ones ahead) and runs its block
    without the turn, `in_turn` False, so one block that hangs cannot hold every later thread of
    its key. Without a timeout it waits for its turn. Hold one key at a time: holding two could
    deadlock with a thread that takes them in the other order.
    """

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._queues: Dict[Hashable, Deque[object]] = {}

    def _leave(self, key: Hashable, queue: Deque[object], ticket: object) -> None:
        """Called with the condition held."""
        queue.remove(ticket)
        if not queue and self._queues.get(key) is queue:
            del self._queues[key]
        self._changed.notify_all()

    @contextmanager
    def hold(self, key: Hashable, timeout: Optional[float] = None) -> Iterator[bool]:
        ticket = object()
        queued = False
        try:
            with self._changed:
                queue = self._queues.setdefault(key, deque())
                queue.append(ticket)
                queued = True
                in_turn = self._changed.wait_for(lambda: queue[0] is ticket, timeout=timeout)
                if not in_turn:
                    self._leave(key, queue, ticket)
                    queued = False
            yield in_turn
        finally:
            if queued:
                with self._changed:
                    self._leave(key, queue, ticket)

    def waiting(self, key: Hashable) -> int:
        """Threads queued behind the one that holds `key`."""
        with self._changed:
            return max(len(self._queues.get(key, ())) - 1, 0)

    def __len__(self) -> int:
        with self._changed:
            return len(self._queues)
