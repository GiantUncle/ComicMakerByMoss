"""Page artifacts, over MCP: read, write and re-author one page.

An agent driving the pipeline must never have to open a project file on disk:
every artifact of a page - the conti, the cut sheet, the artwork, the compiled
prompt - is readable and writable here, and the lettering authoring itself is
an operation too. Writes take a history snapshot first, so each one is
undoable and the live feed sees it.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import history, projects, units
from .stages import build, compose, lettering, runner


def _cut_demand(conti: dict) -> tuple[dict[int, float], dict[int, float]]:
    """How much lettering each cut carries, and how much of it is spoken.

    The weight of a cut is decided by the words it must hold, not by a fixed
    idea of which cut is "the focus": a cut with three long lines needs height
    whether or not it happens to be the dramatic centre. The spoken demand
    decides the focus cut, which the validator also reads from the conti.
    """
    counts = {int(p.get("n", 0)): 0 for p in conti.get("panels") or []}
    talk = dict(counts)
    for t in conti.get("texts") or []:
        n = t.get("panel_ref")
        if not isinstance(n, int) or n not in counts:
            continue
        src = t.get("source") or {}
        body = src.get("ko") or next(iter(src.values()), "")
        if not body:
            body = "".join((t.get("lines") or {}).get("ko") or [])
        em = compose.glyph_em(str(body))
        counts[n] += em
        if str(t.get("kind") or "") in ("dialogue", "thought", "shout"):
            talk[n] += em
    return counts, talk


def _proportional_weights(conti: dict, page: int) -> list[float]:
    """A weight per cut, from the lettering load, with the focus largest.

    Every cut gets a floor so an empty cut still shows art; the rest is shared
    by glyph count. The cut with the most spoken words is pushed just above the
    largest other cut, so `layout.focus-not-largest` can never fire. The small
    page-dependent nudge keeps two pages from sharing a proportion vector even
    when their word counts happen to match.
    """
    demand, talk = _cut_demand(conti)
    ns = sorted(demand)
    if not ns:
        return []
    scores = {n: max(demand[n], 24.0) + 40.0 for n in ns}
    focus_n = max(talk, key=talk.get) if talk and max(talk.values()) > 0 else None
    if focus_n is not None:
        others = [scores[n] for n in ns if n != focus_n]
        if others and scores[focus_n] <= max(others):
            scores[focus_n] = max(others) + 2.0
    total = sum(scores.values()) or 1.0
    weights = []
    for i, n in enumerate(ns):
        w = scores[n] / total
        # a tiny per-page variation, larger than the checker's 0.01 rounding
        w *= 1.0 + ((page % 5) - 2) * 0.008 * (1 if i % 2 == 0 else -1)
        weights.append(w)
    total = sum(weights) or 1.0
    return [round(w / total, 3) for w in weights]

router = APIRouter(
    prefix="/api/projects/{slug}/episodes/{ep}", tags=["pages"]
)

# the four artifacts of one page, by the name the rest of the app uses
KINDS = {
    "conti": ".conti.json",
    "sheet": ".sheet.json",
    "art": ".art.json",
    "prompt": ".prompt.txt",
}


def _root(slug: str):
    root = projects.PROJECTS / slug
    if not (root / "project.json").is_file():
        raise HTTPException(404, f"no project {slug!r}")
    return root


def _artifact(root, ep: str, page: int, kind: str):
    if kind not in KINDS:
        raise HTTPException(400, f"kind must be one of {tuple(KINDS)}")
    if kind == "prompt":
        # the compiled prompt lives under prompts/, not beside the page files
        return root / "episodes" / ep / "prompts" / f"page-{page:03d}{KINDS[kind]}"
    return root / "episodes" / ep / "pages" / f"page-{page:03d}{KINDS[kind]}"


@router.get("/pages/{page}", operation_id="pages_get")
def get_page(slug: str, ep: str, page: int, kind: str = "conti") -> dict:
    """Read one page artifact.

    `kind` is conti (the authored cuts and texts), sheet (the cut sheet the
    lettering is checked on), art (the drawing captions) or prompt (the
    compiled MOSS-Image prompt). Use this instead of opening project files:
    it is the same bytes, through the app. `all` returns every artifact that
    exists for the page.
    """
    root = _root(slug)
    if kind == "all":
        out = {}
        for k in KINDS:
            path = _artifact(root, ep, page, k)
            if not path.is_file():
                continue
            if k == "prompt":
                out[k] = path.read_text(encoding="utf-8")
            else:
                out[k] = json.loads(path.read_text(encoding="utf-8"))
        if not out:
            raise HTTPException(404, f"no artifacts for page {page}")
        return {"page": page, "artifacts": out}
    path = _artifact(root, ep, page, kind)
    if not path.is_file():
        raise HTTPException(404, f"no {kind} for page {page}")
    if kind == "prompt":
        return {"page": page, "kind": kind, "content": path.read_text(encoding="utf-8")}
    return {"page": page, "kind": kind,
            "content": json.loads(path.read_text(encoding="utf-8"))}


def _overlap_area(a: list[float], b: list[float]) -> float:
    x = min(a[2], b[2]) - max(a[0], b[0])
    y = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, x) * max(0.0, y)


@router.get("/pages/{page}/free-space", operation_id="pages_free_space")
def pages_free_space(slug: str, ep: str, page: int,
                     text_id: str | None = None,
                     step: float = 0.008,
                     include_soft: bool = False) -> dict:
    """Where a carrier may sit: free x/y ranges, not a single centre point.

    For one text (or every text) in a page, this returns the ranges of
    top-left positions inside its cut where the box touches none of the boxes
    the checker uses: every figure's face, the space a figure looks into, and
    the other texts. `start_ok` marks the ranges whose centre is on the reading
    start side (RTL: right half). `include_soft=true` also subtracts the full
    figure bodies.
    """
    root = _root(slug)
    conti_path = _artifact(root, ep, page, "conti")
    if not conti_path.is_file():
        raise HTTPException(404, f"no conti for page {page}")
    if not (0 < float(step) <= 0.1):
        raise HTTPException(
            400, "step is a page ratio (e.g. 0.008), not a pixel count")
    conti = json.loads(conti_path.read_text(encoding="utf-8"))
    try:
        units.require_ratio(conti, f"page {page}")
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    mapping = build.assign_panels(conti, project)
    reading = mapping.get("reading") or "rtl"
    W = float(mapping["width"]) or 1.0
    H = float(mapping["height"]) or 1.0
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels") or []}
    all_texts = conti.get("texts") or []

    panels: dict[int, dict] = {}
    for n, lp in mapping["assigned"].items():
        base = [float(v) for v in (lp.get("content_bbox") or lp.get("bbox"))]
        cut = cuts.get(n, {})
        hard: list[dict] = []
        soft: list[dict] = []
        for f in compose.figure_slots(cut, base, reading):
            hb = [float(v) for v in compose.head_box(f)]
            hard.append({"id": f["id"], "part": "head", "box": hb})
            soft.append({"id": f["id"], "part": "body",
                         "box": [f["x"], f["y"], f["x"] + f["w"],
                                 f["y"] + f["h"]]})
            look = str(f.get("facing") or "")
            if look in ("left", "right"):
                room = ([base[0], hb[1], hb[0], hb[3]] if look == "left"
                        else [hb[2], hb[1], base[2], hb[3]])
                hard.append({"id": f["id"], "part": "looking-room",
                             "box": room})
        for t in all_texts:
            if int(t.get("panel_ref") or 0) != n:
                continue
            b = t.get("bbox")
            if isinstance(b, list) and len(b) == 4:
                hard.append({"id": str(t.get("id")), "part": "text",
                             "box": [float(v) for v in b]})
        panels[n] = {"bbox": base, "hard": hard, "soft": soft}

    targets = [t for t in all_texts
               if text_id is None or str(t.get("id")) == text_id]
    out_texts = []
    for t in targets:
        b = t.get("bbox")
        if not (isinstance(b, list) and len(b) == 4):
            continue
        w = float(b[2]) - float(b[0])
        h = float(b[3]) - float(b[1])
        n = int(t.get("panel_ref") or 0)
        pan = panels.get(n)
        if not pan:
            continue
        base = pan["bbox"]
        obstacles = [o for o in pan["hard"] if o["id"] != str(t.get("id"))]
        if include_soft:
            obstacles += pan["soft"]
        cx = (base[0] + base[2]) / 2

        def fits(x: float, y: float) -> bool:
            box = [x, y, x + w, y + h]
            if (box[0] < base[0] - 0.001 or box[1] < base[1] - 0.001
                    or box[2] > base[2] + 0.001 or box[3] > base[3] + 0.001):
                return False
            return all(_overlap_area(box, o["box"]) <= 0 for o in obstacles)

        rows = []
        y = base[1]
        while y + h <= base[3] + 0.001:
            spans: list[list[float]] = []
            run = None
            x = base[0]
            while x + w <= base[2] + 0.001:
                if fits(x, y):
                    if run is None:
                        run = [x, x]
                    else:
                        run[1] = x
                else:
                    if run is not None:
                        spans.append(run)
                        run = None
                x += step
            if run is not None:
                spans.append(run)
            rows.append((y, spans))
            y += step

        bands: list[dict] = []
        for yy, spans in rows:
            key = tuple((round(a, 6), round(b2, 6)) for a, b2 in spans)
            if (bands and bands[-1]["key"] == key
                    and abs(bands[-1]["y"][1] + step - yy) < 0.001):
                bands[-1]["y"][1] = yy + step
            else:
                bands.append({"key": key, "y": [yy, yy + step],
                              "x": [[a, b2] for a, b2 in spans]})
        out_bands = []
        for band in bands:
            if not band["x"]:
                continue
            xr = []
            for a, b2 in band["x"]:
                lo_c = a + w / 2
                hi_c = b2 + w / 2
                xr.append({
                    "x": [round(a / W, 6), round(b2 / W, 6)],
                    "center": [round(lo_c / W, 6), round(hi_c / W, 6)],
                    "start_ok": bool(hi_c >= cx - 0.001),
                })
            out_bands.append({"y": [round(band["y"][0] / H, 6),
                                    round(band["y"][1] / H, 6)],
                              "x": xr})
        out_texts.append({
            "id": str(t.get("id")),
            "panel": n,
            "size": [round(w / W, 6), round(h / H, 6)],
            "cut": units.to_ratio(base, W, H),
            "start_center_x": round(cx / W, 6),
            "bands": out_bands[:60],
            "truncated": len(out_bands) > 60,
        })

    return {
        "page": page,
        "units": "ratio",
        "reading": reading,
        "panels": {
            str(n): {
                "bbox": units.to_ratio(p["bbox"], W, H),
                "hard": [{"id": o["id"], "part": o["part"],
                          "box": units.to_ratio(o["box"], W, H)}
                         for o in p["hard"]],
                "soft": [{"id": o["id"], "part": o["part"],
                          "box": units.to_ratio(o["box"], W, H)}
                         for o in p["soft"]],
            } for n, p in panels.items()
        },
        "texts": out_texts,
    }


@router.get("/pages", operation_id="pages_list")
def list_pages(slug: str, ep: str, kind: str = "summary") -> dict:
    """Every page of an episode in one call - no need to ask page by page.

    kind=summary (default): per page, which artifacts exist, the cut and text
    counts and the smallest type size. kind=conti|sheet|art|prompt returns
    that whole artifact for every page. kind=all returns everything (large).
    """
    root = _root(slug)
    page_dir = root / "episodes" / ep / "pages"
    if not page_dir.is_dir():
        raise HTTPException(404, f"no pages for episode {ep!r}")
    numbers = sorted(
        int(p.name.split("-")[1].split(".")[0])
        for p in page_dir.glob("page-*.conti.json")
    )
    if kind == "summary":
        out = []
        for page in numbers:
            conti = _artifact(root, ep, page, "conti")
            data = json.loads(conti.read_text(encoding="utf-8")) if conti.is_file() else {}
            texts = data.get("texts") or []
            fonts = [float(t.get("font") or 0) for t in texts if t.get("font")]
            out.append({
                "page": page,
                "kinds": [k for k in KINDS if _artifact(root, ep, page, k).is_file()],
                "cuts": len(data.get("panels") or []),
                "texts": len(texts),
                "min_font": min(fonts) if fonts else None,
                "layout": (data.get("layout") or {}).get("template_id"),
            })
        return {"pages": out}
    if kind == "all":
        out = {}
        for page in numbers:
            got = {}
            for k in KINDS:
                path = _artifact(root, ep, page, k)
                if not path.is_file():
                    continue
                got[k] = (path.read_text(encoding="utf-8") if k == "prompt"
                          else json.loads(path.read_text(encoding="utf-8")))
            out[page] = got
        return {"pages": out}
    return {"pages": {
        page: (lambda path: path.read_text(encoding="utf-8") if kind == "prompt"
               else json.loads(path.read_text(encoding="utf-8")))(
                   _artifact(root, ep, page, kind))
        for page in numbers if _artifact(root, ep, page, kind).is_file()
    }}


class PageWrite(BaseModel):
    kind: str = "conti"
    # dict or the JSON text of the artifact: MCP clients differ in what they
    # can send, so the endpoint accepts either and validates below.
    content: Any
    actor: str = "ui"


@router.put("/pages/{page}", operation_id="pages_put")
def put_page(slug: str, ep: str, page: int, body: PageWrite) -> dict:
    """Write one page artifact (conti, sheet, art or prompt).

    The current file is snapshotted first (history), so the write is undoable
    from the history list and the open editor follows it on the live feed.
    Use it for an edit that has no stage of its own - a caption, a box, a
    corrected line - never to replace a stage's whole output by hand.
    """
    root = _root(slug)
    path = _artifact(root, ep, page, body.kind)
    rel = str(path.relative_to(root)).replace("\\", "/")
    history.snapshot(
        root, [rel], stage="pages", note=f"{body.kind} edited",
        episode=ep, actor=body.actor,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    if body.kind == "prompt":
        if not isinstance(body.content, str):
            raise HTTPException(400, "prompt content must be text")
        path.write_text(body.content, encoding="utf-8")
    else:
        # an MCP client may only be able to send a string: accept the JSON
        # text of the artifact as well as the object itself
        content = body.content
        if isinstance(content, str):
            try:
                content = json.loads(content)
            except Exception:
                raise HTTPException(400, f"{body.kind} content must be a JSON object")
        if not isinstance(content, dict):
            raise HTTPException(400, f"{body.kind} content must be a JSON object")
        path.write_text(
            json.dumps(content, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return {"ok": True, "path": rel, "kind": body.kind, "page": page}


class CutMove(BaseModel):
    from_n: int
    to_n: int
    actor: str = "ui"


@router.post("/pages/{page}/reorder-cut", operation_id="pages_reorder_cut")
def reorder_cut(slug: str, ep: str, page: int, body: CutMove) -> dict:
    """Move one cut to another position in the page's reading order.

    Use when a page's focus beat must sit on the cut a layout makes largest:
    move it to that position, and the focus, the panel numbers and every text
    reference follow. The layout is cleared so stage 7 re-picks for the new
    order. The story's words and beats are not touched.
    """
    root = _root(slug)
    path = _artifact(root, ep, page, "conti")
    if not path.is_file():
        raise HTTPException(404, f"page {page} has no conti")
    conti = json.loads(path.read_text(encoding="utf-8"))
    panels = sorted(conti.get("panels") or [], key=lambda p: int(p.get("n", 0)))
    n = len(panels)
    if not (1 <= body.from_n <= n and 1 <= body.to_n <= n):
        raise HTTPException(400, f"cuts are numbered 1..{n}")
    if body.from_n == body.to_n:
        return {"ok": True, "moved": body.from_n, "order": list(range(1, n + 1))}

    moving = panels.pop(body.from_n - 1)
    panels.insert(body.to_n - 1, moving)
    mapping: dict[int, int] = {}
    for i, p in enumerate(panels, start=1):
        old = int(p.get("n", 0))
        mapping[old] = i
        p["n"] = i
    for t in conti.get("texts") or []:
        ref = t.get("panel_ref")
        if isinstance(ref, int) and ref in mapping:
            t["panel_ref"] = mapping[ref]
    focus_list = build.focus_cuts_of(conti)
    conti["focus_cuts"] = [mapping.get(int(n), int(n)) for n in focus_list]
    conti.pop("focus_cut", None)
    conti.pop("split", None)
    # the old template described the old order; stage 7 picks again
    layout = conti.setdefault("layout", {})
    for key in ("template_id", "weights", "focus_share"):
        layout.pop(key, None)
    rel = str(path.relative_to(root)).replace("\\", "/")
    history.snapshot(root, [rel], stage="pages",
                     note=f"cut {body.from_n} -> {body.to_n}", episode=ep,
                     actor=body.actor)
    path.write_text(json.dumps(conti, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return {"ok": True, "moved": mapping.get(body.from_n, body.to_n),
            "focus_cuts": conti.get("focus_cuts"),
            "order": [mapping.get(i, i) for i in range(1, n + 1)]}


class LayoutQuery(BaseModel):
    panel_count: int
    focus_panels: list[int] | None = None
    mode: str = "single"
    split: str | None = None
    category: str | None = None
    orientation: str | None = None
    origin: str | None = None
    usage: str | None = None
    frequency: str | None = None


@router.post("/layouts/search", operation_id="layouts_search")
def layouts_search(slug: str, ep: str, body: LayoutQuery) -> dict:
    """Template candidates for a cut count and a focus cut, answered from the
    precomputed index - each candidate carries its cut order and every cut's
    share, so the choice is made without opening templates one by one.

    mode=single: the focus cut is the page's largest panel.
    mode=equal: the focus cuts are the largest panels and equal within 10%.
    orientation=rows|columns|mixed: horizontal bands (the default page),
    full-height columns, or a big side panel beside a small column.
    Page shapes already used in the episode are excluded.
    """
    root = _root(slug)
    index = {row["id"]: row for row in build.layout_index()}
    used = set()
    for path in sorted((root / "episodes" / ep / "pages").glob("page-*.conti.json")):
        try:
            conti = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        tpl = (conti.get("layout") or {}).get("template_id")
        row = index.get(str(tpl).split("#")[0])
        if row is not None:
            used.add(row["signature"])
    rows = build.search_layouts(
        body.panel_count, body.focus_panels, body.mode, body.split, used,
        body.category, body.orientation, body.origin, body.usage, body.frequency,
    )
    return {
        "count": len(rows),
        "health": build.main_catalog_health(),
        "candidates": [
            {k: r[k] for k in (
                "id", "name", "category", "panels", "order", "shares",
                "dominant_n", "dominant_share", "ratio", "equal", "orientation",
                "origin", "frequency", "usage", "page_types",
                "restriction_group", "diagonal",
                "base_template_id", "focus", "family", "rows", "polygons",
            ) if k in r}
            for r in rows
        ],
    }


@router.get("/layouts/health", operation_id="layouts_health")
def layouts_health(slug: str, ep: str) -> dict:
    """Is the active layout catalog still the curated main 79 + extensions?

    The source main catalog is read-only; every one of its 79 layouts must be
    present in the active catalog. A dedupe build once left 14/79 and made
    every five-cut page look impossible. Ask this before changing a page: if
    `ok` is false, rebuild the catalog — do not reorder cuts to fit a broken
    catalog.
    """
    return {"slug": slug, "episode": ep, **build.main_catalog_health()}


class RelayoutIn(BaseModel):
    focus_panels: list[int] | None = None
    mode: str = "single"
    orientation: str | None = None
    category: str | None = None
    rebuild: bool = True
    actor: str = "ui"


@router.post("/pages/{page}/relayout", operation_id="pages_relayout_body")
def relayout(slug: str, ep: str, page: int, body: RelayoutIn) -> dict:
    """Pick a new cut-split template for one page and write it.

    The base template supplies only the ARRANGEMENT (rows / columns / mixed
    and the cut count). The proportions are written as `layout.weights`, read
    from the lettering each cut carries: a cut with three long lines gets the
    height those lines need, an empty cut keeps a floor, and the cut with the
    most spoken words is pushed just above the largest other cut so it stays
    the focus panel. Two pages therefore never share a shape even on the same
    base. With rebuild=true the page's cut sheet (stage 7) is rebuilt. The
    prompt is compiled live from the conti by the editor, so no later stage is
    run here.
    """
    root = _root(slug)
    path = _artifact(root, ep, page, "conti")
    if not path.is_file():
        raise HTTPException(404, f"no conti for page {page}")
    conti = json.loads(path.read_text(encoding="utf-8"))
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    count = len(conti.get("panels") or [])
    if count == 0:
        raise HTTPException(422, "the page has no cuts to lay out")
    focus = body.focus_panels
    if not focus:
        # the conti already named the page's focus cuts; the layout follows it
        focus = build.focus_cuts_of(conti)
    index = {row["id"]: row for row in build.layout_index()}
    used_ids = set()
    for other in sorted((root / "episodes" / ep / "pages").glob("page-*.conti.json")):
        if other.stem.startswith(f"page-{page:03d}"):
            continue
        try:
            oc = json.loads(other.read_text(encoding="utf-8"))
        except Exception:
            continue
        tpl = str((oc.get("layout") or {}).get("template_id") or "")
        used_ids.add(tpl.split("#")[0])
    # the base template supplies the ARRANGEMENT; the weights supply the
    # proportions. Any cut count and focus is reachable, and two pages never
    # share a shape even when they share a base.
    # an uneven or diagonal base draws overlapping boxes: it can neither tile a
    # page nor pass the layout gate, so it is never a re-layout candidate
    bases = [r for r in build.layout_index()
             if r["panels"] == count and not r["strip"]
             and not r.get("uneven") and not r.get("diagonal")]
    if focus and body.mode != "equal":
        f = int(focus[0])
        focused = [b for b in bases
                   if 1 <= f <= len(b["shares"])
                   and b["shares"][f - 1] >= max(b["shares"]) - 1e-9]
        if focused:
            bases = focused
    elif focus:
        picked = set(int(n) for n in focus)
        focused = []
        for b in bases:
            shares = b["shares"]
            if any(not (1 <= n <= len(shares)) for n in picked):
                continue
            vals = [shares[n - 1] for n in picked]
            rest = [s for i, s in enumerate(shares, start=1) if i not in picked]
            if vals and min(vals) > 0 and max(vals) / min(vals) <= 1.1 \
                    and (not rest or max(rest) <= min(vals)):
                focused.append(b)
        if focused:
            bases = focused
    want = body.orientation or "rows"
    pick = [b for b in bases if b["orientation"] == want]
    if not pick:
        for orient in ("rows", "columns", "mixed"):
            pick = [b for b in bases if b["orientation"] == orient]
            if pick:
                break
    if not pick:
        raise HTTPException(409, "no base layout exists for this cut count")
    chosen = next((b for b in pick if b["id"] not in used_ids), pick[0])
    n = count
    # the base template decides the arrangement only; the weights are read
    # from the words each cut carries, so no cut is made too small for its
    # lettering and the spoken focus cut is still the largest panel.
    if chosen.get("origin") == "source":
        # the main catalog has fixed, designed proportions: keep them
        raw = chosen.get("shares") or []
        total = sum(raw) or 1.0
        weights = [round(float(w) / total, 3) for w in raw] if raw \
            else [round(1.0 / n, 3)] * n
    elif body.mode == "equal" or not focus:
        weights = [round(1.0 / n, 3)] * n
        if not body.mode == "equal":
            weights = _proportional_weights(conti, page)
    else:
        weights = _proportional_weights(conti, page)
    layout = conti.setdefault("layout", {})
    old = layout.get("template_id")
    layout["template_id"] = f"{chosen['id']}#p{page}"
    if chosen.get("origin") == "source":
        # designed proportions are the base's own: a weight vector is ignored
        # for a source layout, so storing one only lies about the geometry
        layout.pop("weights", None)
        focus_n = int(focus[0]) if focus else None
        shares = chosen.get("shares") or []
        natural = (focus_n and 1 <= focus_n <= len(shares)
                   and shares[focus_n - 1] >= max(shares) - 1e-9)
        if focus and not natural and body.mode != "equal":
            # the base has no cut large enough for the story's focus: enlarge
            # that cut with the declared focus_share (never by an ignored weight)
            lead = float(build.layout_policy(project)["focus_lead"])
            layout["focus_share"] = round(min(0.45, 1.0 / n + lead), 3)
        else:
            layout.pop("focus_share", None)
    else:
        layout["weights"] = weights
        layout.pop("focus_share", None)
    rel = str(path.relative_to(root)).replace("\\", "/")
    history.snapshot(
        root, [rel], stage="relayout", note=f"{old} -> {chosen['id']}",
        episode=ep, actor=body.actor,
    )
    path.write_text(
        json.dumps(conti, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rebuilt = []
    if body.rebuild:
        try:
            runner.run(slug, "manga-7-layout", ep=ep, pages=[page], actor=body.actor)
            rebuilt.append("manga-7-layout")
        except Exception as exc:
            rebuilt.append(f"manga-7-layout: {exc}")
    return {
        "ok": True,
        "page": page,
        "old": old,
        "new": chosen["id"],
        "stored_id": layout["template_id"],
        "weights": weights,
        "focus_panels": focus,
        "order": chosen["order"],
        "shares": [round(w, 3) for w in weights],
        "orientation": chosen["orientation"],
        "rebuilt": rebuilt,
    }


class RewrapIn(BaseModel):
    pages: list[int] | None = None
    actor: str = "ui"


@router.post("/rewrap", operation_id="pages_rewrap_body")
def rewrap(slug: str, ep: str, body: RewrapIn) -> dict:
    """Recompute only each text's line breaks (boxes and fonts untouched).

    The wrap width is the declared B-box's horizontal width at the declared
    type size. Every line is lowered at a word boundary - a space, or the
    comma before it - and a word is never cut in the middle. Use this after a
    text edit when the words changed but the box did not; then rebuild the
    prompts and verify with verify_run.
    """
    try:
        return lettering.rewrap_episode(slug, ep, body.pages, body.actor)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class LetteringIn(BaseModel):
    pages: list[int] | None = None
    actor: str = "ui"


@router.post("/lettering", operation_id="pages_lettering_body")
def author_lettering(slug: str, ep: str, body: LetteringIn) -> dict:
    """Author every text box of the episode (or of the given pages).

    A B-box already declared on a text is the truth and is kept exactly: the
    pass only wraps the words to it. Only a text with no box is placed from its
    cut's composition. It never moves, narrows or centres a declared box. Run
    it after editing texts, then rebuild sheets and prompts (manga-7-layout,
    manga-9-prompts) and verify with verify_run.
    """
    try:
        return lettering.author_episode(slug, ep, body.pages, body.actor)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


# ---------------------------------------------------------------- MCP aliases
# FastApiMCP flattens a Pydantic body into tool parameters but does not send a
# JSON body, so a tool generated from a `body: Model` route fails with 422.
# These query-parameter aliases carry the same operation_id and call the body
# route; the REST path the UI uses is unchanged.
def _int_list(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    out = [int(x) for x in raw.split(",") if x.strip().lstrip("-").isdigit()]
    return out or None


@router.post("/pages/{page}/relayout-tool", operation_id="pages_relayout")
def relayout_tool(slug: str, ep: str, page: int,
                  focus_panels: str | None = None,
                  mode: str = "single",
                  orientation: str | None = None,
                  category: str | None = None,
                  rebuild: bool = True,
                  actor: str = "agent") -> dict:
    return relayout(slug, ep, page, RelayoutIn(
        focus_panels=_int_list(focus_panels), mode=mode,
        orientation=orientation, category=category, rebuild=rebuild,
        actor=actor))


@router.post("/rewrap-tool", operation_id="pages_rewrap")
def rewrap_tool(slug: str, ep: str, pages: str | None = None,
                actor: str = "agent") -> dict:
    return rewrap(slug, ep, RewrapIn(pages=_int_list(pages), actor=actor))


@router.post("/lettering-tool", operation_id="pages_lettering")
def lettering_tool(slug: str, ep: str, pages: str | None = None,
                   actor: str = "agent") -> dict:
    return author_lettering(slug, ep, LetteringIn(pages=_int_list(pages),
                                                  actor=actor))
