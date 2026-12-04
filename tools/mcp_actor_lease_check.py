r"""P2 verification: an MCP write records who wrote it, and a second writer is told.

Run it against a backend whose CM_PROJECTS points at a throwaway directory —
the check creates a project, so it must not touch the real projects/.

  $env:CM_PROJECTS = "$env:TEMP\cm-actor-check"
  uvicorn app.main:app --port 8000
  python tools/mcp_actor_lease_check.py

Part 1 goes through MCP end to end: create project, create episode, replace
the source with actor="mcp:probe", then read the history list back and assert
the snapshot carries that actor.
Part 2 exercises the write lease in-process, because a real stage run needs a
model and minutes: holding a lease means the next caller gets 409 naming the
holder, and releasing it lets the next one through.
"""

from __future__ import annotations

import json
import sys

import httpx

BASE = "http://127.0.0.1:8000"
MCP = BASE + "/mcp"
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}
PROBE_ACTOR = "mcp:probe"
SLUG = "actor-lease-check"
EP = "ep01"


def _payload(text: str) -> dict:
    if not text.strip():          # the initialized notification answers 202 with no body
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
        self.client = httpx.Client(timeout=180)

    def post(self, body: dict) -> dict:
        h = dict(HEADERS)
        if self.sid:
            h["mcp-session-id"] = self.sid
            h["mcp-protocol-version"] = "2025-03-26"
        r = self.client.post(MCP, json=body, headers=h)
        self.sid = self.sid or r.headers.get("mcp-session-id")
        out = _payload(r.text)
        if r.status_code != 200 and "error" in out:
            raise RuntimeError(f"{body.get('method')} -> {out['error']}")
        return out

    def connect(self) -> None:
        self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                              "clientInfo": {"name": "actor-lease-check", "version": "1"}}})
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, name: str, args: dict) -> dict:
        out = self.post({"jsonrpc": "2.0", "id": 99, "method": "tools/call",
                         "params": {"name": name, "arguments": args}})
        res = out.get("result", {})
        if res.get("isError"):
            raise RuntimeError(f"{name} failed: {json.dumps(res)[:400]}")
        text = "".join(c.get("text", "") for c in res.get("content", []))
        return json.loads(text) if text.strip().startswith(("[", "{")) else {"text": text}


def part1() -> list[str]:
    problems: list[str] = []
    m = Mcp()
    m.connect()

    m.call("projects_create", {"slug": SLUG, "title": {"ko": "검증", "en": "check"}})
    m.call("projects_episode_create", {"slug": SLUG, "id": EP})
    print(f"created project {SLUG} / episode {EP} through MCP")

    # write #1: the first save has nothing to snapshot, so it creates the file
    # only. Write #2 is the one that must leave a snapshot behind — and that is
    # what this check reads.
    m.call("projects_source_put", {
        "slug": SLUG, "ep": EP, "mode": "provided",
        "text": "첫 번째 원문입니다.", "actor": PROBE_ACTOR,
    })
    m.call("projects_source_put", {
        "slug": SLUG, "ep": EP, "mode": "provided",
        "text": "두 번째 원문입니다.", "actor": PROBE_ACTOR,
    })

    hist = m.call("projects_history_list", {"slug": SLUG})
    ours = [h for h in hist if h.get("stage") in ("manga-1-source", "comic-1-brief")]
    print(f"history entries for the source writes: {len(ours)}")
    if not ours:
        problems.append("no snapshot was taken for the source write — it used to write nothing")
    else:
        meta = ours[0]
        print(f"  actor={meta.get('actor')!r} note={meta.get('note')!r} files={len(meta.get('files', []))}")
        if meta.get("actor") != PROBE_ACTOR:
            problems.append(f"snapshot actor is {meta.get('actor')!r}, expected {PROBE_ACTOR!r}")
        if not any("novel.txt" in f for f in meta.get("files", [])):
            problems.append(f"snapshot did not carry the source file: {meta.get('files')}")

    # and a write that sends no actor must still default to "ui"
    m.call("projects_source_put", {
        "slug": SLUG, "ep": EP, "mode": "provided", "text": "세 번째 원문입니다.",
    })
    hist2 = m.call("projects_history_list", {"slug": SLUG})
    default_actor = next((h.get("actor") for h in hist2
                          if h.get("stage") in ("manga-1-source", "comic-1-brief")), None)
    print(f"  default actor (no actor sent): {default_actor!r}")
    if default_actor != "ui":
        problems.append(f"default actor is {default_actor!r}, expected 'ui'")
    return problems


def part2() -> list[str]:
    problems: list[str] = []
    sys.path.insert(0, "app/backend")
    from fastapi import HTTPException
    from app.stages import router

    async def scenario() -> None:
        async with router._lease(SLUG, EP, PROBE_ACTOR):
            holder = router._HOLDERS.get((SLUG, EP))
            print(f"lease held by {holder!r}")
            if holder != PROBE_ACTOR:
                problems.append(f"holder is {holder!r}, expected {PROBE_ACTOR!r}")
            try:
                async with router._lease(SLUG, EP, "ui"):
                    problems.append("second writer was NOT refused — the lease is not exclusive")
            except HTTPException as e:
                detail = e.detail if isinstance(e.detail, dict) else {"detail": e.detail}
                print(f"second writer refused: {e.status_code} {detail}")
                if e.status_code != 409:
                    problems.append(f"expected 409, got {e.status_code}")
                if detail.get("holder") != PROBE_ACTOR:
                    problems.append(f"409 does not name the holder: {detail}")
        # released — a later writer must get in
        async with router._lease(SLUG, EP, "ui"):
            pass
        print("after release, a later writer got in")

    import asyncio
    asyncio.run(scenario())
    return problems


def main() -> int:
    problems = part1() + part2()
    print()
    if problems:
        print("P2 FAIL:")
        for p in problems:
            print("  - " + p)
        return 1
    print("P2 PASS — actor is recorded, and a second writer is refused with the holder named")
    return 0


if __name__ == "__main__":
    sys.exit(main())