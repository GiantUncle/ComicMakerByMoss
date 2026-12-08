"""Readable floor: a cut must hold its own text at 12px, not a squeezed box."""

from __future__ import annotations

from ..stages import build, compose
from .issues import issue

def capacity(conti: dict, project: dict) -> list[dict]:
    """Every cut must hold its own text at a readable size.

    The lettering pass can shrink to the floor, and a page of 10px words is a
    failed page even when every box technically fits. This is the check that
    happens at the conti itself: if the words need less than READABLE px, the
    cut is too small for the story it carries - re-split the page, enlarge the
    cut, or shorten the text.
    """
    out: list[dict] = []
    readable = 12.0
    mapping = build.assign_panels(conti, project)
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    for t in conti.get("texts", []):
        n = int(t.get("panel_ref") or 0)
        lp = mapping["assigned"].get(n)
        if lp is None:
            continue
        base = lp.get("content_bbox") or lp.get("bbox")
        figures = compose.figure_slots(cuts.get(n, {}), base,
                                       mapping.get("reading") or "rtl")
        src = t.get("source") or {}
        variants = [str(src[k]) for k in ("ko", "en", "ja") if src.get(k)]
        if not variants:
            variants = ["".join((t.get("lines") or {}).get("ko") or [])]
        _, box, _ = compose.author_box(
            base, figures, variants, str(t.get("kind") or "dialogue"),
            mapping["reading"], [], t.get("speaker") or None, readable,
            strict=True, floor=readable, bubble=str(t.get("bubble") or "round"),
        )
        if box is None:
            out.append(issue(
                "error", "text.cut-too-small", str(t.get("id")),
                f"this cut cannot hold the text at {readable:.0f}px - re-split the "
                "page, enlarge the cut, or shorten the text (never squeeze it)"))
    return out


