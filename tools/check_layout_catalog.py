#!/usr/bin/env python3
"""Validate the layout catalog: schema, geometry, origins, metadata, duplicates.

  python tools/check_layout_catalog.py [catalog.json]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_layout_catalog as b  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / ".opencode" / "skills" / "manga-craft" / "templates" / "layout-catalog.json"
FREQ = {"Core layout", "Standard", "Use sparingly", "Frequency limited", "Special use"}


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    data = json.loads(path.read_text(encoding="utf-8"))
    errors: list[str] = []
    warnings: list[str] = []

    templates = data.get("templates") or []
    main = [t for t in templates if t.get("origin") == "source"]
    ext = [t for t in templates if t.get("origin") == "extension"]
    if data.get("templateCount") != len(templates):
        errors.append(f"templateCount {data.get('templateCount')} != {len(templates)}")
    if len(main) != 79:
        warnings.append(f"main catalog is {len(main)}, expected 79")
    if not ext:
        warnings.append("no extensions")

    main_ids = {t["id"] for t in main}
    seen: set[str] = set()
    for t in templates:
        tid = str(t.get("id") or "")
        if not tid:
            errors.append("template without id")
            continue
        if tid in seen:
            errors.append(f"duplicate id {tid}")
        seen.add(tid)
        if t.get("origin") not in ("source", "extension"):
            errors.append(f"{tid}: bad origin")
        if t.get("catalogRole") not in ("main", "extension"):
            errors.append(f"{tid}: bad catalogRole")
        if not isinstance(t.get("editable"), bool):
            errors.append(f"{tid}: editable must be bool")
        if t.get("frequency") not in FREQ:
            errors.append(f"{tid}: unknown frequency {t.get('frequency')!r}")
        if not t.get("usage"):
            errors.append(f"{tid}: empty usage")
        if not t.get("family"):
            errors.append(f"{tid}: empty family")
        panels = t.get("panels") or []
        if t.get("panelCount") != len(panels):
            errors.append(f"{tid}: panelCount {t.get('panelCount')} != {len(panels)}")
        if sum(t.get("rows") or []) != len(panels):
            errors.append(f"{tid}: rows {t.get('rows')} != panels {len(panels)}")
        orders = [int(p.get("order", 0)) for p in panels]
        if orders != list(range(1, len(panels) + 1)):
            errors.append(f"{tid}: orders are not 1..n: {orders}")
        focus_n = int((t.get("focus") or {}).get("n", 0))
        if focus_n not in orders:
            errors.append(f"{tid}: focus.n {focus_n} not in orders")
        share = float((t.get("focus") or {}).get("share", 0))
        if not (0.0 <= share <= 1.0):
            errors.append(f"{tid}: focus.share {share}")
        for p in panels:
            poly = p.get("polygon") or []
            if len(poly) < 3:
                errors.append(f"{tid}/{p.get('id')}: polygon")
                continue
            xs = [float(q[0]) for q in poly]
            ys = [float(q[1]) for q in poly]
            if min(xs) < -0.5 or max(xs) > 1000.5 or min(ys) < -0.5 or max(ys) > 1500.5:
                errors.append(f"{tid}/{p.get('id')}: polygon outside canvas")
            box = p.get("bbox") or []
            if len(box) != 4 or not (0 <= box[0] <= box[2] <= 1
                                     and 0 <= box[1] <= box[3] <= 1):
                errors.append(f"{tid}/{p.get('id')}: bad bbox {box}")
        if t.get("origin") == "extension":
            base = t.get("baseTemplateId")
            if base and base not in main_ids:
                errors.append(f"{tid}: baseTemplateId {base!r} not a main id")
        if t.get("assets"):
            warnings.append(f"{tid}: assets are not empty (previews must be on demand)")

    # active duplicates (main vs main with modifiers is allowed)
    active = templates
    duplicates = 0
    for i in range(len(active)):
        for j in range(i + 1, len(active)):
            a, c = active[i], active[j]
            if a.get("modifiers") or c.get("modifiers"):
                continue
            if b.duplicate_score(a, c) > 0:
                duplicates += 1
                if duplicates <= 10:
                    errors.append(f"duplicate {a['id']} ~ {c['id']}")
    if duplicates > 10:
        errors.append(f"... and {duplicates - 10} more duplicate pairs")

    by_count: dict[int, int] = {}
    for t in templates:
        n = int(t["panelCount"])
        by_count[n] = by_count.get(n, 0) + 1
    main_by_count: dict[int, int] = {}
    for t in main:
        n = int(t["panelCount"])
        main_by_count[n] = main_by_count.get(n, 0) + 1
    main_five = main_by_count.get(5, 0) / max(1, len(main))
    if main_five < 0.5:
        warnings.append(f"main 5-panel share is {main_five:.0%}, expected >=50%")

    print(f"catalog: {path}")
    print(f"templates={len(templates)} main={len(main)} extensions={len(ext)}")
    print("panels:", dict(sorted(by_count.items())))
    print("main panels:", dict(sorted(main_by_count.items())))
    print(f"main 5-panel share: {main_five:.0%}")
    for w in warnings:
        print("WARN", w)
    for e in errors:
        print("ERROR", e)
    print(f"{len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
