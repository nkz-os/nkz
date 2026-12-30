"""Arrival-order turns per entity, for request threads of one process.

Two notifications of the same entity can be handled at the same time by different
threads; without a turn the older one may be written last and stay as the current value.
Turns live in this process: they say nothing about another worker or replica.
"""

import threading
from collections import deque
from contextlib import contextmanager
from typing import Deque, Dict, Hashable, Iterator


class EntityTurns:
    """`with turns.hold(key):` runs one thread at a time per key, first come first served.

    Hold one key at a time: holding two could deadlock with a thread that takes them in
    the other order.
    """

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._queues: Dict[Hashable, Deque[object]] = {}

    @contextmanager
    def hold(self, key: Hashable) -> Iterator[None]:
        ticket = object()
        with self._changed:
            queue = self._queues.setdefault(key, deque())
            queue.append(ticket)
        try:
            with self._changed:
                self._changed.wait_for(lambda: queue[0] is ticket)
            yield
        finally:
            with self._changed:
                queue.remove(ticket)
                if not queue:
                    del self._queues[key]
                self._changed.notify_all()

    def waiting(self, key: Hashable) -> int:
        """Threads queued behind the one that holds `key`."""
        with self._changed:
            return max(len(self._queues.get(key, ())) - 1, 0)

    def __len__(self) -> int:
        with self._changed:
            return len(self._queues)
