"""P1 verification: MCP handshake over Streamable HTTP against a live backend.

Boots nothing itself — expects uvicorn on 127.0.0.1:8000. Checks the three
things that matter: initialize, tools/list (count + names), and one real
tools/call, because a mounted server that lists but cannot call is not done.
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


def post(client: httpx.Client, sid: str | None, body: dict) -> tuple[int, dict, str | None]:
    h = dict(HEADERS)
    if sid:
        # the Streamable HTTP spec requires both: the session the server issued
        # and the protocol version the two sides negotiated at initialize.
        h["mcp-session-id"] = sid
        h["mcp-protocol-version"] = "2025-03-26"
    r = client.post(MCP, json=body, headers=h, timeout=120)
    new_sid = r.headers.get("mcp-session-id")
    text = r.text
    # a streamable-HTTP reply may be a single JSON body or one SSE data: frame
    payload = None
    if text.strip().startswith("{"):
        payload = json.loads(text)
    else:
        for line in text.splitlines():
            if line.startswith("data:"):
                payload = json.loads(line[5:].strip())
                break
    return r.status_code, payload, new_sid


def main() -> int:
    problems: list[str] = []
    with httpx.Client() as c:
        code, init, sid = post(c, None, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "comicmaker-p1-check", "version": "1"},
            },
        })
        print(f"initialize: HTTP {code}  session={bool(sid)}")
        if code != 200 or not init or "result" not in init:
            print("  body:", str(init)[:300])
            problems.append("initialize failed")
        else:
            info = init["result"].get("serverInfo", {})
            print(f"  server: {info.get('name')} {info.get('version')}")
        if not sid:
            problems.append("no mcp-session-id returned")

        if sid:
            code, _, _ = post(c, sid, {"jsonrpc": "2.0", "method": "notifications/initialized"})
            print(f"initialized: HTTP {code}")

            code, tools, _ = post(c, sid, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            names = [t["name"] for t in (tools or {}).get("result", {}).get("tools", [])]
            print(f"tools/list: HTTP {code}  count={len(names)}")
            if len(names) < 40:
                problems.append(f"only {len(names)} tools, expected ~47")
            for want in ("stages_status", "stages_run", "projects_list", "stages_review",
                         "derive_comic_page", "skills_list"):
                if want not in names:
                    problems.append(f"missing tool {want}")
            print("  sample:", ", ".join(sorted(names)[:12]))

            # one real call — a read, so nothing on disk changes
            code, res, _ = post(c, sid, {
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "projects_list", "arguments": {}},
            })
            ok = code == 200 and "result" in (res or {})
            content = (res or {}).get("result", {}).get("content", [])
            text = content[0].get("text", "")[:120] if content else ""
            print(f"tools/call projects_list: HTTP {code}  ok={ok}  -> {text}")
            if not ok:
                problems.append("projects_list call failed")

            # a tool that takes arguments, so the schema path is covered too
            slug = "nostalgia-candy"
            code, res, _ = post(c, sid, {
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "stages_status",
                           "arguments": {"slug": slug, "episode": "ep01"}},
            })
            body = (res or {}).get("result", {})
            ok = code == 200 and "content" in body and not body.get("isError")
            listing = body.get("content", [])
            snippet = listing[0].get("text", "")[:160] if listing else ""
            print(f"tools/call stages_status({slug}): HTTP {code}  ok={ok}")
            print(f"  -> {snippet}")
            if not ok:
                problems.append("stages_status call failed")

    print()
    if problems:
        print("P1 FAIL:")
        for p in problems:
            print("  - " + p)
        return 1
    print("P1 PASS — MCP is live at /mcp")
    return 0


if __name__ == "__main__":
    sys.exit(main())