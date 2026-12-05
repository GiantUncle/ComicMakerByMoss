r"""P3 verification: a change made from outside the browser arrives on the feed.

Run against a backend whose CM_PROJECTS points at a throwaway directory — the
check creates a project there.

  $env:CM_PROJECTS = "$env:TEMP\cm-sse-check"
  uvicorn app.main:app --port 8000
  python tools/sse_check.py

Two halves:

  in-process  the bus carries a frame from a worker thread to the stream, with
              the right shape — deterministic, no clock, no model
  live        open the SSE endpoint, then change the source through MCP and
              watch the frame arrive on the open connection

Both are needed: the first proves the bus, the second proves that a write made
from outside the browser reaches a connection that was already open.
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time

import httpx

BASE = "http://127.0.0.1:8000"
MCP = BASE + "/mcp"
SSE = BASE + "/api/projects/sse-check/events"
H = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
SLUG = "sse-check"
EP = "ep01"
TIMEOUT = 30.0


def _payload(text: str) -> dict:
    if not text.strip():
        return {}
    if text.strip().startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    raise RuntimeError(f"no JSON in reply: {text[:200]}")


class Mcp:
    def __init__(self) -> None:
        self.sid: str | None = None
        self.c = httpx.Client(timeout=120)

    def post(self, body: dict) -> dict:
        h = dict(H)
        if self.sid:
            h["mcp-session-id"] = self.sid
            h["mcp-protocol-version"] = "2025-03-26"
        r = self.c.post(MCP, json=body, headers=h)
        self.sid = self.sid or r.headers.get("mcp-session-id")
        return _payload(r.text)

    def connect(self) -> None:
        self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                              "clientInfo": {"name": "sse-check", "version": "1"}}})
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, name: str, args: dict) -> dict:
        out = self.post({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                         "params": {"name": name, "arguments": args}})
        res = out.get("result", {})
        if res.get("isError"):
            raise RuntimeError(f"{name} failed: {json.dumps(res)[:300]}")
        text = "".join(c.get("text", "") for c in res.get("content", []))
        return json.loads(text) if text.strip().startswith(("[", "{")) else {"text": text}


# --------------------------------------------------------------------- in-process
def in_process() -> list[str]:
    problems: list[str] = []
    sys.path.insert(0, "app/backend")
    from app import events

    frames: queue.Queue[str] = queue.Queue()

    def consume() -> None:
        for frame in events.stream(SLUG):
            # a frame that starts with ":" is a keep-alive comment, not an event
            if not frame.startswith("data:"):
                continue
            frames.put(frame)
            if '"t": "write"' in frame:
                return

    t = threading.Thread(target=consume, daemon=True)
    t.start()
    time.sleep(0.3)                                  # let it subscribe

    # published from a worker thread, exactly as history.snapshot does
    def publisher() -> None:
        events.emit(SLUG, "write", stage="manga-1-source", note="probe",
                    episode=EP, actor="mcp:probe", sid="20261205-000000",
                    files=["episodes/ep01/source/novel.txt"], time="2026-12-05T00:00:00")

    threading.Thread(target=publisher, daemon=True).start()

    try:
        frame = frames.get(timeout=TIMEOUT)
    except queue.Empty:
        return ["the bus never delivered a frame to the stream"]

    print(f"stream frame: {frame.strip()[:160]}")
    if not frame.startswith("data: "):
        problems.append(f"frame is not a data frame: {frame!r}")
        return problems
    ev = json.loads(frame[6:])
    for key, want in (("t", "write"), ("stage", "manga-1-source"), ("actor", "mcp:probe")):
        if ev.get(key) != want:
            problems.append(f"event {key} is {ev.get(key)!r}, expected {want!r}")
    if "episodes/ep01/source/novel.txt" not in ev.get("files", []):
        problems.append(f"event lost the file it changed: {ev.get('files')}")
    return problems


# ------------------------------------------------------------------------ live
def live() -> list[str]:
    problems: list[str] = []
    seen: queue.Queue[str] = queue.Queue()

    # the project must exist before the stream is opened — the endpoint 404s on
    # an unknown slug, and a browser would only ever open it for a real project
    m = Mcp()
    m.connect()
    m.call("projects_create", {"slug": SLUG})
    m.call("projects_episode_create", {"slug": SLUG, "id": EP})

    def watch() -> None:
        with httpx.Client(timeout=180) as c:
            with c.stream("GET", SSE, headers={"Accept": "text/event-stream"}) as r:
                if r.status_code != 200:
                    seen.put(f"__err__{r.status_code}")
                    return
                for line in r.iter_lines():
                    if line.startswith("data:"):
                        seen.put(line[5:].strip())

    t = threading.Thread(target=watch, daemon=True)
    t.start()
    time.sleep(1.0)                                  # let the connection open

    # write #1 has nothing to snapshot; write #2 is the one that emits
    m.call("projects_source_put", {"slug": SLUG, "ep": EP, "mode": "provided",
                                   "text": "첫 번째 원문입니다.", "actor": "mcp:probe"})
    m.call("projects_source_put", {"slug": SLUG, "ep": EP, "mode": "provided",
                                   "text": "두 번째 원문입니다.", "actor": "mcp:probe"})
    print("two source writes done through MCP; waiting for the feed")

    deadline = time.time() + 40
    payloads: list[dict] = []
    while time.time() < deadline:
        try:
            raw = seen.get(timeout=2)
        except queue.Empty:
            if payloads:
                break
            continue
        if raw.startswith("__err__"):
            problems.append(f"SSE endpoint returned {raw[7:]}")
            break
        payloads.append(json.loads(raw))
        print(f"  live event: {json.dumps(payloads[-1], ensure_ascii=False)[:150]}")
        if any(p.get("t") == "write" for p in payloads):
            break

    if not payloads:
        problems.append("no event arrived on an already-open SSE connection")
        return problems
    w = next((p for p in payloads if p.get("t") == "write"), None)
    if w is None:
        problems.append("only non-write events arrived")
    else:
        if w.get("actor") != "mcp:probe":
            problems.append(f"live event actor is {w.get('actor')!r}")
        if not any("novel.txt" in f for f in w.get("files", [])):
            problems.append(f"live event lost its files: {w.get('files')}")
    return problems


def main() -> int:
    problems = in_process() + live()
    print()
    if problems:
        print("P3 FAIL:")
        for p in problems:
            print("  - " + p)
        return 1
    print("P3 PASS — a write made outside the browser reaches the open feed")
    return 0


if __name__ == "__main__":
    sys.exit(main())