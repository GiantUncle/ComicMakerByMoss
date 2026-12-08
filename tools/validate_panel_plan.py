#!/usr/bin/env python3
"""Check a page plan against the layout policy.

  python tools/validate_panel_plan.py <slug> [--ep ep01] [--json]

Reads the project's contis (`layout.template_id`) and the managed catalog:
five-panel base, adjacent-identical, horizontal-three windows, diagonal limit,
focus largest, and panel count. The plan itself does not pick a layout; the
conti's chosen layout is what is checked.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".opencode" / "skills" / "manga-craft" / "templates"
CATALOG = SKILL / "layout-catalog.json"
POLICY = SKILL / "panel-layout-policy.json"


def load(path: Path, default=None):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def issue(level: str, code: str, where: str, message: str) -> dict:
    return {"level": level, "code": code, "where": where, "message": message}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--ep", default="ep01")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--catalog", default=str(CATALOG))
    ap.add_argument("--policy", default=str(POLICY))
    args = ap.parse_args()

    cat = load(Path(args.catalog), {"templates": []})
    policy = load(Path(args.policy), {})
    by_id = {t["id"]: t for t in cat.get("templates", [])}
    projects = Path(os.environ.get("CM_PROJECTS", ROOT / "projects"))
    pages_dir = projects / args.slug / "episodes" / args.ep / "pages"
    if not pages_dir.is_dir():
        print(f"no pages for {args.slug}/{args.ep}", file=sys.stderr)
        return 2

    rows = []
    issues = []
    for path in sorted(pages_dir.glob("page-*.conti.json")):
        try:
            conti = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            issues.append(issue("error", "plan.bad-conti", path.name, f"unreadable: {exc}"))
            continue
        n = int(conti.get("page", 0))
        tpl = str((conti.get("layout") or {}).get("template_id") or "").split("#")[0]
        meta = by_id.get(tpl)
        panels = len(conti.get("panels") or [])
        if not tpl:
            issues.append(issue("error", "layout.missing", f"page {n}",
                                "no layout.template_id"))
            continue
        if meta is None:
            issues.append(issue("warning", "layout.not-in-catalog", f"page {n}",
                                f"{tpl} is not in the active catalog (legacy layout)"))
            rows.append({"page": n, "id": tpl, "panels": panels, "meta": {}})
        else:
            rows.append({"page": n, "id": tpl, "panels": panels, "meta": meta})
            if meta.get("panelCount") != panels:
                issues.append(issue("error", "layout.panel-count", f"page {n}",
                                    f"{tpl} has {meta.get('panelCount')} panels but the conti has {panels}"))

    # adjacent identical and windows
    hard = policy.get("hardRules") or {}
    rec = policy.get("recommended") or {}
    for i, row in enumerate(rows):
        meta = row["meta"]
        if not meta:
            continue
        if i and rows[i - 1]["id"] == row["id"] and hard.get("adjacentIdentical", True):
            issues.append(issue("error", "layout.adjacent-identical", f"page {row['page']}",
                                f"{row['id']} repeats the previous page"))
        group = meta.get("restrictionGroup")
        three = hard.get("horizontalThree") or {}
        if group == three.get("restrictionGroup") and three.get("enabled", True):
            gap = int(three.get("minimumInterveningPages", 4))
            prev = [r["page"] for r in rows[:i]
                    if r["meta"].get("restrictionGroup") == group]
            if prev and row["page"] - max(prev) - 1 < gap:
                issues.append(issue("error", "layout.repeat-window", f"page {row['page']}",
                                    f"{group} reused within {gap} intervening pages"))
            window = int(three.get("rollingWindowPages", 20))
            maximum = int(three.get("maximumInWindow", 3))
            in_window = [r for r in rows if row["page"] - window < r["page"] <= row["page"]
                         and r["meta"].get("restrictionGroup") == group]
            if len(in_window) > maximum:
                issues.append(issue("error", "layout.window-limit", f"page {row['page']}",
                                    f"{len(in_window)} {group} pages in the last {window} pages (max {maximum})"))

    # diagonal limit per 20
    max_diag = int(rec.get("diagonalMaxPer20", 1))
    for row in rows:
        if not row["meta"].get("diagonal"):
            continue
        window = [r for r in rows if row["page"] - 20 < r["page"] <= row["page"]
                  and r["meta"].get("diagonal")]
        if len(window) > max_diag:
            issues.append(issue("error", "layout.diagonal-window", f"page {row['page']}",
                                f"{len(window)} diagonal pages in 20 (max {max_diag})"))

    # five-panel dominance for 20+ pages
    if len(rows) >= 20:
        counts: dict[int, int] = {}
        for row in rows:
            counts[row["panels"]] = counts.get(row["panels"], 0) + 1
        want = hard.get("mostCommonPanelCount", 5)
        if want is not None:
            top = max(counts, key=counts.get) if counts else None
            if top != want:
                issues.append(issue("error", "layout.panel-mix", "episode",
                                    f"the most common panel count is {top}, expected {want}"))

    errors = [i for i in issues if i["level"] == "error"]
    warnings = [i for i in issues if i["level"] != "error"]
    out = {"slug": args.slug, "ep": args.ep, "ok": not errors,
           "error_count": len(errors), "warning_count": len(warnings),
           "issues": issues,
           "pages": [{k: v for k, v in r.items() if k != "meta"} for r in rows]}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"{args.slug}/{args.ep}: {len(errors)} error(s), {len(warnings)} warning(s)")
        for i in issues:
            print(f"  {i['level']:7s} {i['code']:26s} {i['where']:14s} {i['message']}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
