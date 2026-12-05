"""The live feed — every change the pipeline makes, pushed to the browser.

Two writers, one screen. The web UI changes things when you click, and an
agent driving /mcp changes things from outside; either way the change lands in
`projects/<slug>/`. This module is what makes those changes visible without a
refresh.

Where events come from: the two places that see every write.

  `history.snapshot()`  — one funnel. Every write in the app snapshots first,
                          so this catches stage runs, retakes, template swaps,
                          cast edits and source replaces alike.
  `runner.run()`        — start and end of a stage, which a snapshot cannot
                          give: a first run has nothing to snapshot, and the
                          snapshot does not know how long the work took.

Threading: the runner runs in a threadpool (see stages/router.py), so publish
arrives from a worker thread. `queue.Queue` is the one primitive that is safe
from both sides, and the SSE generator below is a plain sync generator, which
Starlette iterates in its own thread. No asyncio is involved, so a slow or dead
browser cannot stall the pipeline that is emitting.
"""

from __future__ import annotations

import json
import queue
import threading
from collections import defaultdict
from typing import Any, Iterator

# how long a connection waits for an event before sending a comment. Browsers
# and proxies drop an idle stream; a comment keeps the line warm without the
# client having to parse anything.
HEARTBEAT_SECONDS = 15.0


class Bus:
    """Per-project subscriber lists. No subscribers means the event is dropped."""

    def __init__(self) -> None:
        self._subs: dict[str, list[queue.Queue]] = defaultdict(list)
        self._lock = threading.Lock()

    def subscribe(self, slug: str) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subs[slug].append(q)
        return q

    def unsubscribe(self, slug: str, q: queue.Queue) -> None:
        with self._lock:
            subs = self._subs.get(slug)
            if not subs:
                return
            try:
                subs.remove(q)
            except ValueError:
                pass
            if not subs:
                self._subs.pop(slug, None)

    def publish(self, slug: str, kind: str, **fields: Any) -> None:
        with self._lock:
            subs = list(self._subs.get(slug, ()))
        if not subs:
            return
        payload = json.dumps({"t": kind, **fields}, ensure_ascii=False)
        for q in subs:
            q.put(payload)

    def watchers(self, slug: str) -> int:
        with self._lock:
            return len(self._subs.get(slug, ()))


BUS = Bus()


def emit(slug: str, kind: str, **fields: Any) -> None:
    """Publish from anywhere, including a worker thread."""
    if not slug:
        return
    BUS.publish(slug, kind, **fields)


def stream(slug: str) -> Iterator[str]:
    """SSE frames for one project, until the client goes away."""
    q = BUS.subscribe(slug)
    try:
        # a comment on connect tells the client it is live, without making it
        # parse a payload
        yield ": connected\n\n"
        while True:
            try:
                payload = q.get(timeout=HEARTBEAT_SECONDS)
            except queue.Empty:
                yield ": keep-alive\n\n"
                continue
            yield f"data: {payload}\n\n"
    finally:
        BUS.unsubscribe(slug, q)