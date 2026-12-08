"""Layout rules: the one place a page's geometry is judged.

`runner` uses the selection predicates; `stages/validate` and the episode
checker use the same predicates after the fact. A layout that passes selection
therefore cannot fail the checker on a different threshold.
"""

from __future__ import annotations

import json

from ..stages import build
from .issues import issue

NEAR_DUP = 0.03


def layout_panel_count(template_id: str | None) -> int | None:
    """Panels a layout id lays out, from the catalog or either library."""
    if not template_id:
        return None
    cat = build.catalog_layout(template_id)
    if cat is not None:
        return int(cat.get("panelCount", len(cat.get("panels", []))))
    for tpl in build.library()["templates"]:
        if tpl["id"] == template_id:
            return sum(len(tier["panels"]) for tier in tpl["tiers"])
    moss = build.moss_layout(template_id)
    if moss is not None:
        return len(moss["panels"])
    return None


def tier_size(tier: str) -> tuple[int, int] | None:
    sizes = build.library()["sizes"]
    if tier not in sizes:
        return None
    return sizes[tier]["w"], sizes[tier]["h"]


def panel_size_issues(panels: list[dict], width: int, height: int,
                      focus_cuts: list[int] | None = None,
                      policy: dict | None = None) -> list[tuple[str, str]]:
    """A panel may not be shrunk below a readable share of the page.

    Returns `(code, message)` so every caller reports the same violation code.
    """
    pol = {**build.DEFAULT_LAYOUT, **(policy or {})}
    focus = {int(n) for n in (focus_cuts or [])}
    out: list[tuple[str, str]] = []
    min_w = width * float(pol["min_panel_w"])
    min_h = height * float(pol["min_panel_h"])
    areas = [max(0.0, (p["bbox"][2] - p["bbox"][0]) *
                 (p["bbox"][3] - p["bbox"][1])) for p in panels]
    total = sum(areas) or 1.0
    fair = 1.0 / max(1, len(panels))
    if panels:
        fx0 = min(p["bbox"][0] for p in panels)
        fy0 = min(p["bbox"][1] for p in panels)
        fx1 = max(p["bbox"][2] for p in panels)
        fy1 = max(p["bbox"][3] for p in panels)
        mx = round(width * float(pol["margin_x"]))
        my = round(height * float(pol["margin_y"]))
        if (abs(fx0 - mx) > 2 or abs(fy0 - my) > 2
                or abs(width - fx1 - mx) > 2 or abs(height - fy1 - my) > 2):
            out.append((
                "layout.panel-too-small",
                f"the page margin is {round(fx0)},{round(fy0)} — every "
                f"page keeps the same {mx}px/{my}px margin"))
    max_focus = min(0.45, fair + float(pol["focus_lead"]))
    for i, p in enumerate(panels):
        share = areas[i] / total
        if share < 0.5 * fair:
            out.append((
                "layout.panel-share",
                f"cut {p.get('n', '?')} holds {share:.0%} of the page — "
                f"the fair share is {fair:.0%}, so no cut may fall below "
                f"{0.5 * fair:.0%}"))
        if int(p.get("n", 0)) in focus and share > max_focus + 0.02:
            out.append((
                "layout.focus-share",
                f"the focus cut holds {share:.0%} of the page; with "
                f"{len(panels)} cuts the cap is {max_focus:.0%} — "
                "enlarging it further would erase the other cuts"))
        b = p["bbox"]
        w = b[2] - b[0]
        h = b[3] - b[1]
        n = p.get("n", "?")
        if w < min_w or h < min_h:
            out.append((
                "layout.panel-too-small",
                f"cut {n} is {round(w)}x{round(h)}px — every cut keeps "
                f"at least {round(min_w)}px wide and {round(min_h)}px tall"))
        elif h > 0 and w / h < 0.25:
            out.append((
                "layout.panel-too-small",
                f"cut {n} is {round(w)}x{round(h)}px (aspect {w / h:.2f}) "
                "— a sliver narrower than 1:4 is not a drawable panel"))
    return out


def focus_shape_problems(template_id: str, layout: dict,
                         focus_cuts: list[int] | None,
                         policy: dict | None = None) -> list[str]:
    """Does the page's actual geometry carry the moments it says it is about?

    - no focus cut: the cuts are equal (a sequence, not a hierarchy).
    - one focus cut: it is the largest, visibly.
    - two or three: they are the largest and within 10% of each other.
    """
    focus = [int(n) for n in (focus_cuts or [])]
    tier = layout.get("size_tier") or "M"
    reading = layout.get("reading") or "rtl"
    weights = layout.get("weights")
    single = focus[0] if len(focus) == 1 else None
    try:
        panels, _ = build.panel_boxes(
            template_id, tier, reading, weights,
            layout.get("focus_share"), single, policy)
    except Exception:
        return []
    if not panels:
        return []
    areas = {int(p.get("n", 0)): max(
        0.0, (p["bbox"][2] - p["bbox"][0]) * (p["bbox"][3] - p["bbox"][1]))
        for p in panels}
    values = list(areas.values())
    if not values or min(values) <= 0:
        return []
    if not focus:
        total = sum(values) or 1.0
        fair = 1.0 / max(1, len(values))
        lead = float(({**build.DEFAULT_LAYOUT, **(policy or {})})["focus_lead"])
        if max(values) / total > fair + lead + 1e-9:
            return ["a page with no focus cut must be cut evenly — "
                    "one cut leads the others by more than the focus allowance"]
        return []
    picked = [areas[n] for n in focus if n in areas]
    if len(picked) != len(focus):
        return []
    rest = [a for n, a in areas.items() if n not in focus]
    if len(focus) == 1:
        f = picked[0]
        top = max(values)
        if f < top - 1e-6:
            return ["a page with one focus cut needs that cut to be the largest panel"]
        if rest and max(rest) > 0 and f <= max(rest) * 1.01:
            return ["the focus cut is not visibly larger than the next panel"]
        return []
    if rest and min(picked) + 1e-6 < max(rest):
        return ["the focus cuts must be the largest panels on the page"]
    if max(picked) / min(picked) > 1.1:
        return ["the focus cuts must be within 10% of each other"]
    return []


def layout_vec(template_id: str, tier: str, reading: str,
               weights: list[float] | None,
               focus_share: float | None = None,
               focus_n: int | None = None,
               policy: dict | None = None) -> tuple | None:
    """The page shape the renderer instantiates, normalized for comparison."""
    try:
        boxes, _ = build.panel_boxes(template_id, tier, reading, weights,
                                     focus_share, focus_n, policy)
        width, height = build.tier_size(tier)
        return tuple((b["bbox"][0] / width, b["bbox"][1] / height,
                      b["bbox"][2] / width, b["bbox"][3] / height)
                     for b in boxes)
    except Exception:
        return None


def near(a: tuple | None, b: tuple | None) -> bool:
    if not a or not b or len(a) != len(b):
        return False
    return sum(abs(x - y) for pa, pb in zip(a, b)
               for x, y in zip(pa, pb)) / (4 * len(a)) < NEAR_DUP


def layout_policy_issues(contis: list[dict], project: dict) -> list[dict]:
    """Panel count, one-use, near-duplicates, mix and restriction windows."""
    cat = build.layout_catalog()
    if not cat:
        return []
    try:
        policy = json.loads(build._res(
            "manga-craft/templates/panel-layout-policy.json"
        ).read_text(encoding="utf-8"))
    except Exception:
        policy = {}
    by_id = {t["id"]: t for t in cat.get("templates", [])}
    hard = policy.get("hardRules") or {}
    rec = policy.get("recommended") or {}
    out: list[dict] = []
    rows: list[dict] = []
    for conti in sorted(contis, key=lambda c: int(c.get("page", 0))):
        n = int(conti.get("page", 0))
        tpl = str((conti.get("layout") or {}).get("template_id") or "").split("#")[0]
        if not tpl:
            out.append(issue("error", "layout.missing", f"page {n}",
                             "no layout.template_id"))
            continue
        meta = by_id.get(tpl)
        panels = len(conti.get("panels") or [])
        weights = (conti.get("layout") or {}).get("weights")
        focus_share = (conti.get("layout") or {}).get("focus_share")
        focus_list = build.focus_cuts_of(conti)
        focus_n = focus_list[0] if len(focus_list) == 1 else None
        if meta is None:
            out.append(issue(
                "warning", "layout.not-in-catalog", f"page {n}",
                f"{tpl} is not in the active catalog (legacy layout)"))
            rows.append({"page": n, "id": tpl, "panels": panels, "meta": {},
                         "weights": weights, "focus_share": focus_share,
                         "focus_n": focus_n, "focus_cuts": focus_list})
            continue
        rows.append({"page": n, "id": tpl, "panels": panels, "meta": meta,
                     "weights": weights, "focus_share": focus_share,
                     "focus_n": focus_n, "focus_cuts": focus_list})
        if int(meta.get("panelCount", panels)) != panels:
            out.append(issue(
                "error", "layout.panel-count", f"page {n}",
                f"{tpl} has {meta.get('panelCount')} panels but the conti "
                f"has {panels}"))

    first_by_id: dict[str, int] = {}
    for row in rows:
        prev = first_by_id.get(row["id"])
        if prev is not None:
            out.append(issue(
                "error", "layout.reused-base", f"page {row['page']}",
                f"{row['id']} is already on page {prev} — one layout is used "
                "once per episode, not repeated with smaller weights"))
        else:
            first_by_id[row["id"]] = row["page"]

    tier = project.get("canvas", {}).get("tier", "M")
    reading = project.get("reading_direction", "rtl")
    width, height = build.tier_size(tier)
    pol = build.layout_policy(project)
    vecs: dict[int, list[tuple]] = {}
    for row in rows:
        if not row["meta"]:
            continue
        try:
            boxes, _ = build.panel_boxes(row["id"], tier, reading,
                                         row.get("weights"),
                                         row.get("focus_share"),
                                         row.get("focus_n"), pol)
        except Exception:
            continue
        vecs[row["page"]] = [
            (b["bbox"][0] / width, b["bbox"][1] / height,
             b["bbox"][2] / width, b["bbox"][3] / height) for b in boxes]
        if build.uneven_gutters(vecs[row["page"]]):
            out.append(issue(
                "error", "layout.uneven-gutters", f"page {row['page']}",
                "the gutters between neighbouring cuts are not one width — "
                "a 60px gap beside a 10px one reads as a broken page, not a "
                "layout"))
        for code, message in panel_size_issues(
                boxes, width, height, row.get("focus_cuts"), pol):
            out.append(issue("error", code, f"page {row['page']}", message))

    for j, row in enumerate(rows):
        va = vecs.get(row["page"])
        if not va:
            continue
        for prev in rows[:j]:
            vb = vecs.get(prev["page"])
            if not vb or len(va) != len(vb) or prev["id"] == row["id"]:
                continue
            if near(va, vb):
                delta = sum(abs(x - y) for pa, pb in zip(va, vb)
                            for x, y in zip(pa, pb)) / (4 * len(va))
                out.append(issue(
                    "error", "layout.near-duplicate", f"page {row['page']}",
                    f"the panels sit within {delta:.1%} of page "
                    f"{prev['page']} ({row['id']} vs {prev['id']}) — this is "
                    "the same composition, not a new page"))
                break

    if len(rows) >= 4:
        mix = rec.get("panelMix") or {}
        lo = int((project.get("panels") or {}).get("min") or 1)
        hi = int((project.get("panels") or {}).get("max") or 9)
        want = {int(k): float(v) for k, v in mix.items()
                if lo <= int(k) <= hi and float(v) > 0}
        total_w = sum(want.values())
        counts: dict[int, int] = {}
        for row in rows:
            counts[row["panels"]] = counts.get(row["panels"], 0) + 1
        if total_w:
            drift = max(3.0, len(rows) * 0.15)
            for cuts, weight in sorted(want.items(), reverse=True):
                expected = len(rows) * weight / total_w
                got = counts.get(cuts, 0)
                if abs(got - expected) > drift:
                    out.append(issue(
                        "error", "layout.panel-mix", "episode",
                        f"{got} pages have {cuts} cuts; the mix asks for about "
                        f"{expected:.1f} ({weight / total_w:.0%}) — choose each "
                        "page's count from its information so the episode keeps "
                        "the 5-heavy distribution"))

    for i, row in enumerate(rows):
        meta = row["meta"]
        if not meta:
            continue
        if i and rows[i - 1]["id"] == row["id"] and hard.get("adjacentIdentical", True):
            out.append(issue(
                "error", "layout.adjacent-identical", f"page {row['page']}",
                f"{row['id']} repeats the previous page"))
        group = meta.get("restrictionGroup")
        three = hard.get("horizontalThree") or {}
        if group and group == three.get("restrictionGroup") and three.get("enabled", True):
            gap = int(three.get("minimumInterveningPages", 4))
            prev = [r["page"] for r in rows[:i]
                    if r["meta"].get("restrictionGroup") == group]
            if prev and row["page"] - max(prev) - 1 < gap:
                out.append(issue(
                    "error", "layout.repeat-window", f"page {row['page']}",
                    f"{group} reused within {gap} intervening pages"))
            window = int(three.get("rollingWindowPages", 20))
            maximum = int(three.get("maximumInWindow", 3))
            in_window = [r for r in rows if row["page"] - window < r["page"] <= row["page"]
                         and r["meta"].get("restrictionGroup") == group]
            if len(in_window) > maximum:
                out.append(issue(
                    "error", "layout.window-limit", f"page {row['page']}",
                    f"{len(in_window)} {group} pages in the last {window} pages "
                    f"(max {maximum})"))

    max_diag = int(rec.get("diagonalMaxPer20", 1))
    for row in rows:
        if not row["meta"].get("diagonal"):
            continue
        window = [r for r in rows if row["page"] - 20 < r["page"] <= row["page"]
                  and r["meta"].get("diagonal")]
        if len(window) > max_diag:
            out.append(issue(
                "error", "layout.diagonal-window", f"page {row['page']}",
                f"{len(window)} diagonal pages in 20 (max {max_diag})"))

    if len(rows) >= 20:
        counts: dict[int, int] = {}
        for row in rows:
            counts[row["panels"]] = counts.get(row["panels"], 0) + 1
        want = hard.get("mostCommonPanelCount", 5)
        if want is not None and counts:
            top = max(counts, key=counts.get)
            if top != want:
                out.append(issue(
                    "error", "layout.panel-mix", "episode",
                    f"the most common panel count is {top}, expected {want}"))
    return out
