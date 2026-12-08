"""Derive endpoints: the things that are recomputed, never stored.

Compiling a prompt and drawing its preview are both pure functions of the stored
artifacts plus the current view state (language, canvas tier). Nothing here
writes to disk.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import projects
from ..stages import build
from . import preview

router = APIRouter(prefix="/api/derive", tags=["derive"])

# Canvas tiers, mirrored from manga-craft/templates/layouts.json so the preview
# can resolve a tier without reading the library for every request.
TIERS: dict[str, tuple[int, int]] = {
    "S": (704, 992),
    "M": (992, 1408),
    "L": (1248, 1760),
    "XL": (1408, 1984),
}


def tier_size(tier: str) -> tuple[int, int]:
    if tier not in TIERS:
        raise HTTPException(400, f"unknown canvas tier {tier!r}")
    return TIERS[tier]


class PreviewIn(BaseModel):
    prompt: str            # the compiled prompt, as text
    width: int | None = None
    height: int | None = None
    tier: str | None = "M"


@router.post("/preview", operation_id="derive_preview")
def post_preview(body: PreviewIn) -> dict[str, Any]:
    """Draw a compiled prompt.

    The prompt text may be a bare JSON object or the pasted form that carries the
    trigger line on the first line, so strip anything before the first brace.
    """
    raw = body.prompt.strip()
    brace = raw.find("{")
    if brace < 0:
        raise HTTPException(400, "no JSON object found in the prompt")
    try:
        prompt = json.loads(raw[brace:])
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"prompt is not valid JSON: {e}")

    if "items" not in prompt:
        raise HTTPException(400, "the prompt has no items")

    if body.width and body.height:
        width, height = body.width, body.height
    else:
        width, height = tier_size(body.tier or "M")

    return preview.build(prompt, width, height)


@router.get("/tiers", operation_id="derive_tiers")
def get_tiers() -> dict[str, list[int]]:
    return {k: list(v) for k, v in TIERS.items()}


@router.get("/templates", operation_id="derive_templates")
def get_templates(slug: str | None = None) -> list[dict[str, Any]]:
    """Every layout a project may pick: the merged main + extension catalog.

    Each entry carries the geometry (boxes and polygons), the focus share, the
    origin (source main / extension), and the managed metadata (frequency, usage,
    restriction group). The picker draws from the polygons; no preview assets.
    """
    detail: bool | None = None
    if slug:
        path = projects.PROJECTS / slug / "project.json"
        if path.is_file():
            detail = json.loads(path.read_text(encoding="utf-8")).get("detail_panels", False)

    catalog = build.catalog_summary()
    if catalog:
        return catalog

    out: list[dict[str, Any]] = list(build.tier_layout_summary())
    for m in build.moss_layout_summary(detail):
        out.append({
            "id": m["id"], "name_en": m["name_en"], "name_ja": m["name"],
            "panels": m["panels"], "tiers": 0, "source": "moss",
            "detail": m["detail"], "inset": m["inset"], "category": m["category"],
            "focus": m["focus"],
        })
    return out


class ComicPageIn(BaseModel):
    slug: str
    episode: str
    page: int
    lang: str | None = None       # ko | en | ja — recompiles the lettering
    tier: str | None = None       # S | M | L | XL — recompiles at another size


@router.post("/comic-page", operation_id="derive_comic_page")
def post_comic_page(body: ComicPageIn) -> dict[str, Any]:
    """Recompile one comic page for a chosen language.

    A comic scene already holds every line in ko/en/ja, so the language button is
    a recompile, never a translation (design D6): the same frame, the same drawing,
    only the lettering swapped to the chosen language.
    """
    root = projects.PROJECTS / body.slug
    if not (root / "project.json").is_file():
        raise HTTPException(404, f"no project {body.slug!r}")
    scene_path = root / "episodes" / body.episode / "pages" / f"page-{body.page:03d}.scene.json"
    if not scene_path.is_file():
        raise HTTPException(404, f"no comic scene for {body.episode} page {body.page}")

    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    bible_path = root / "bible" / "characters.json"
    bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else {"characters": []}
    scene = json.loads(scene_path.read_text(encoding="utf-8"))

    lang = body.lang or project.get("languages", {}).get("default", "ko")
    if lang not in ("ko", "en", "ja"):
        raise HTTPException(400, f"unknown language {lang!r}")
    tier = body.tier or project.get("canvas", {}).get("tier", "M")
    if tier not in TIERS:
        raise HTTPException(400, f"unknown canvas tier {tier!r}")

    characters = {c["id"]: c for c in bible.get("characters", [])}
    draft = build.compile_single_frame(scene, project, characters, lang, tier_override=tier)
    prompt = build.compile_draft(draft)
    data = json.loads(prompt[prompt.index("{"):])
    return {
        "lang": lang,
        "tier": tier,
        "prompt": prompt,
        "negative": build.negative(build.negative_style(project)),
        "preview": preview.build(data, draft["width"], draft["height"]),
        "characters": scene.get("characters", []),
    }


def _attach_fonts(page_model: dict[str, Any], conti: dict[str, Any], scale: float = 1.0) -> None:
    """Give each text shape the size its box was authored for.

    The composition pass declares a box at a fixed letter size; that size is
    stored with the text. The preview draws the declared box at exactly that
    size, so words are never re-fitted to their carrier after the fact.
    Boxes are matched by their page ratio first (so the match survives a
    canvas tier change), then by their pixel box.
    """
    width = float(page_model.get("width") or 1)
    height = float(page_model.get("height") or 1)
    by_box: dict[tuple[int, int, int, int], float] = {}
    by_ratio: list[tuple[tuple[float, float, float, float], float]] = []
    for t in conti.get("texts", []):
        size = t.get("font")
        if not isinstance(size, (int, float)):
            continue
        b = t.get("bbox")
        if isinstance(b, list) and len(b) == 4:
            by_box[tuple(int(round(float(v))) for v in b)] = float(size)
        r = t.get("bbox_ratio")
        if isinstance(r, list) and len(r) == 4:
            by_ratio.append((tuple(float(v) for v in r), float(size)))
    for shape in page_model.get("shapes", []):
        if shape.get("kind") != "text":
            continue
        key = (
            int(round(shape["x"])),
            int(round(shape["y"])),
            int(round(shape["x"] + shape["w"])),
            int(round(shape["y"] + shape["h"])),
        )
        size = by_box.get(key)
        if size is None and by_ratio:
            ratio = (
                shape["x"] / width,
                shape["y"] / height,
                (shape["x"] + shape["w"]) / width,
                (shape["y"] + shape["h"]) / height,
            )
            best = min(by_ratio, key=lambda rs: max(abs(a - b) for a, b in zip(rs[0], ratio)))
            if max(abs(a - b) for a, b in zip(best[0], ratio)) <= 0.004:
                size = best[1]
        if size is not None:
            shape["font"] = round(size * scale, 1)


class PageIn(BaseModel):
    slug: str
    episode: str
    page: int
    lang: str | None = None       # defaults to the project's language
    tier: str | None = None       # redraw at another canvas size


def _attach_refs(model: dict, conti: dict, scale: float) -> None:
    """Give every text shape the id of the conti text it was compiled from.

    The validator reports by conti id ('p7-d2'), the page draws by shape; the
    two meet by box, scaled to the tier being drawn.
    """
    boxes: list[tuple[list[float], str, bool, str]] = []
    for t in conti.get("texts", []):
        b = t.get("bbox")
        if isinstance(b, list) and len(b) == 4:
            boxes.append(([float(v) * scale for v in b], str(t.get("id")),
                          bool(t.get("vertical")), str(t.get("speaker") or "")))
    if not boxes:
        return
    for s in model.get("shapes", []):
        if s.get("kind") != "text":
            continue
        box = [s["x"], s["y"], s["x"] + s["w"], s["y"] + s["h"]]
        best, best_d, best_v, best_sp = None, 1e9, False, ""
        for b, tid, vertical, speaker in boxes:
            dist = sum(abs(b[i] - box[i]) for i in range(4))
            if dist < best_d:
                best, best_d, best_v, best_sp = tid, dist, vertical, speaker
        if best is not None and best_d <= 30.0 * scale:
            s["ref"] = best
            s["speaker"] = best_sp
            # the conti declares whether the words run down the box; the
            # renderer must not re-infer it from the box's proportions
            s["vertical"] = best_v


@router.post("/page", operation_id="derive_page")
def post_page(body: PageIn) -> dict[str, Any]:
    """Rebuild one stored page for a language and a canvas tier.

    This is why the language button is free: the conti already holds all three
    languages, so the page is recompiled, never retranslated. Nothing is written.
    """
    root = projects.PROJECTS / body.slug
    if not (root / "project.json").is_file():
        raise HTTPException(404, f"no project {body.slug!r}")

    conti_path = root / "episodes" / body.episode / "pages" / f"page-{body.page:03d}.conti.json"
    if not conti_path.is_file():
        raise HTTPException(404, f"no conti for {body.episode} page {body.page}")

    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    bible_path = root / "bible" / "characters.json"
    bible = json.loads(bible_path.read_text(encoding="utf-8")) if bible_path.is_file() else {"characters": []}
    conti = json.loads(conti_path.read_text(encoding="utf-8"))

    lang = body.lang or project.get("languages", {}).get("default", "ko")
    if lang not in ("ko", "en", "ja"):
        raise HTTPException(400, f"unknown language {lang!r}")
    tier = body.tier or project.get("canvas", {}).get("tier", "M")
    if tier not in TIERS:
        raise HTTPException(400, f"unknown canvas tier {tier!r}")

    characters = {c["id"]: c for c in bible.get("characters", [])}
    try:
        draft = build.build_page(conti, project, characters, lang, tier_override=tier)
        prompt = build.compile_draft(draft)
    except ValueError as e:
        raise HTTPException(422, f"the page does not compile: {e}")

    data = json.loads(prompt[prompt.index("{"):])
    width, height = tier_size(tier)
    page_model = preview.build(data, width, height)
    proj_tier = (project.get("canvas") or {}).get("tier", "M")
    scale = height / tier_size(proj_tier)[1]
    _attach_fonts(page_model, conti, scale)
    _attach_refs(page_model, conti, scale)
    tpl_id = str((conti.get("layout") or {}).get("template_id") or "").split("#")[0]
    meta = next((r for r in build.layout_index() if r["id"] == tpl_id), None)
    return {
        "lang": lang,
        "tier": tier,
        "prompt": prompt,
        "negative": build.negative(build.negative_style(project)),
        "preview": page_model,
        "layout": conti.get("layout", {}),
        "layout_meta": ({k: meta[k] for k in
                         ("name", "usage", "frequency", "page_types",
                          "origin", "family") if k in meta} if meta else {}),
        "page_type": conti.get("page_type"),
        "split": conti.get("split", "sequence"),
        # the page's reading direction, so the editor can show it instead of
        # leaving it implicit in the project file
        "reading": ((conti.get("layout") or {}).get("reading")
                    or project.get("reading_direction", "rtl")),
        "panel_count": len(conti.get("panels", [])),
        # the cuts' reading jobs and rough figure slots, for the page editor
        "panels": preview.panel_meta(page_model, conti),
    }
