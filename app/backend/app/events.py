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
import time
from collections import defaultdict
from pathlib import Path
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


def watch_projects(root: Path, interval: float = 1.0) -> None:
    """Publish a `write` event whenever a project file changes on disk.

    The two writers above only see changes that go through the app. An agent
    editing a conti with a script writes straight to disk, and the browser
    still has to follow it: this thread keeps each file's mtime and reports
    the ones that moved, in the same `write` shape the UI already handles.
    The first sighting of a file only records it - starting the server must
    not replay every page as "changed".
    """
    seen: dict[str, float] = {}
    while True:
        try:
            for path in root.glob("*/episodes/*/pages/page-*.json"):
                key = str(path)
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                if seen.get(key) == mtime:
                    continue
                first = key not in seen
                seen[key] = mtime
                if first:
                    continue
                slug = path.relative_to(root).parts[0]
                emit(slug, "write", files=[str(path.relative_to(root / slug)).replace("\\", "/")],
                     actor="disk", note="file changed on disk")
        except Exception:
            pass          # a deleted project mid-scan is not a reason to die
        time.sleep(interval)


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