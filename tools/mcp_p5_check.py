"""P5 verification: the agent-facing verification and contract tools.

Run against a backend on 127.0.0.1:8000 that points at the real projects/ (the
checks read a real episode, so a scratch project would only prove that the
scripts can be spawned).

  python tools/mcp_p5_check.py
"""

from __future__ import annotations

import json
import sys

import httpx

BASE = "http://127.0.0.1:8000"
MCP = BASE + "/mcp"
H = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
SLUG = "nostalgia-candy"
EP = "ep01"


def payload(text: str) -> dict:
    if not text.strip():
        return {}
    if text.strip().startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    raise RuntimeError(f"no JSON: {text[:200]}")


def main() -> int:
    problems: list[str] = []
    with httpx.Client(timeout=3600) as c:
        r = c.post(MCP, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                              "params": {"protocolVersion": "2025-03-26",
                                         "capabilities": {},
                                         "clientInfo": {"name": "p5", "version": "1"}}},
                   headers=H)
        sid = r.headers.get("mcp-session-id")
        h = dict(H)
        h["mcp-session-id"] = sid
        h["mcp-protocol-version"] = "2025-03-26"
        c.post(MCP, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=h)

        def call(name: str, args: dict, allow_error: bool = False):
            o = c.post(MCP, json={"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                  "params": {"name": name, "arguments": args}}, headers=h)
            j = payload(o.text)
            res = j.get("result", {})
            if res.get("isError") and not allow_error:
                raise RuntimeError(f"{name}: {json.dumps(res, ensure_ascii=False)[:300]}")
            text = "".join(x.get("text", "") for x in res.get("content", []))
            return json.loads(text) if text.strip().startswith(("[", "{")) else {"text": text}

        tools = payload(c.post(MCP, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                               headers=h).text)
        names = [t["name"] for t in tools.get("result", {}).get("tools", [])]
        for want in ("verify_run", "stages_contract", "stages_review"):
            if want not in names:
                problems.append(f"missing tool {want}")
        print(f"tools/list: {len(names)} (verify_run, stages_contract present)")

        con = call("stages_contract", {"stage": "manga-4-conti"})
        print(f"contract: stage={con.get('stage')} n={con.get('n')} per_block={con.get('per_block')} "
              f"produces={con.get('produces')}")
        if not (con.get("contract") or "").strip():
            problems.append("the conti contract came back empty")
        if not con.get("routine"):
            problems.append("no routine in the contract")
        unknown = call("stages_contract", {"stage": "nope-9"}, allow_error=True)
        msg = json.dumps(unknown, ensure_ascii=False)
        print(f"unknown stage -> refused: {'404' in msg or 'unknown stage' in msg}")
        if "unknown stage" not in msg:
            problems.append("an unknown stage was not refused")

        v = call("verify_run", {"slug": SLUG, "ep": EP, "actor": "mcp:p5"})
        print(f"verify_run: ok={v.get('ok')} errors={v.get('error_count')} warnings={v.get('warning_count')}")
        print(f"  parts: {list(v.get('parts', {}))}")
        if "problems" in v and v["problems"]:
            problems.append(f"verify_run reported problems: {v['problems'][:2]}")
        ep = v.get("parts", {}).get("check_episode.py", {})
        if not ep.get("ok"):
            problems.append("check_episode.py did not report ok")
        art = v.get("parts", {}).get("audit_artwork.py", {})
        if not art.get("ok"):
            problems.append("audit_artwork.py did not report ok")

    print()
    if problems:
        print("P5 FAIL:")
        for p in problems:
            print("  - " + p)
        return 1
    print("P5 PASS — an agent can run the checks and read a stage's contract through MCP")
    return 0


if __name__ == "__main__":
    sys.exit(main())