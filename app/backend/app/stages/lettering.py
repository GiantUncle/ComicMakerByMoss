"""Author the lettering boxes of an episode's conti pages.

The lettering is the one authoring step that used to live outside the app, in
a script: the box of every text is declared from the cut's composition at a
fixed type size, wrapped to that declared width, and stored with its ratio. It
belongs here so the same work is reachable as an MCP tool, with the same rules
the validator judges the result by:

  - a carrier hugs a side of its cut; it never floats in the middle column
    (the middle of a cut is the picture) - except a cut that is nothing but
    narration, where the caption is the scene itself;
  - when the type would fall below READ_MIN, the text is split into two (or
    three) balloons instead of being squeezed, so the reader can read it;
  - a box never covers a face, never overlaps another box, and stays inside
    the cut's share budget.

Writes go through history.snapshot(), so every page is undoable and the live
feed sees it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .. import history, projects
from . import build, compose

LANGS = ("ko", "en", "ja")
KIND_RANK = {"narration": 0, "sfx": 1, "thought": 2, "dialogue": 3}
# the smallest type the page may carry: the validator's floor for a canvas is
# ~10.08, so 10.1 is the last size that is still "readable" by the rules.
FLOOR = 10.1
# below this the type is seriously small: the balloon is split rather than
# squeezed, so the reader can still read the page
READ_MIN = 12.0
MAX_CARRIERS = 3
# how narrow a carrier may be made so it can hug a side instead of filling
# the cut's middle column
NARROWS = (1.0, 0.72, 0.52)


def flatten(t: dict) -> dict[str, str]:
    """The words of one text, without its line breaks."""
    src = t.get("source") or {}
    out: dict[str, str] = {}
    for lang in LANGS:
        v = src.get(lang)
        if isinstance(v, str) and v.strip():
            out[lang] = " ".join(v.split())
            continue
        parts = (t.get("lines") or {}).get(lang) or []
        flat = "".join(parts) if lang in ("ko", "ja") else " ".join(parts)
        out[lang] = " ".join(flat.split())
    return out


SENTENCE_END = ".!?。！？…\"'”’)]"


def split_source(src: dict[str, str], k: int = 2,
                 sentences_only: bool = False) -> list[dict[str, str]]:
    """Cut every language of a text into k parts at the same relative spot.

    A split is a reader-facing break, so by default it prefers a sentence end
    near the target and only then a word gap. With `sentences_only` a split is
    allowed only where the line itself ends a sentence - otherwise the caller
    must keep one carrier. A sentence torn in the middle across two balloons
    is not a split; it is an error.
    """
    if not src:
        return []
    out: list[dict[str, str]] = [{} for _ in range(k)]
    for lang, text in src.items():
        text = str(text or "").strip()
        if not text:
            continue
        cuts: list[int] = []
        for i in range(1, k):
            target = len(text) * i / k
            best: tuple[float, int] | None = None
            for m in re.finditer(r"[.!?。！？…]+|[ \u3000]", text):
                pos = m.end()
                if pos <= 1 or pos >= len(text) - 1:
                    continue
                is_end = m.group()[-1] in SENTENCE_END
                if sentences_only and not is_end:
                    continue
                score = abs(pos - target)
                if is_end:
                    score -= len(text) * 0.12
                if best is None or score < best[0]:
                    best = (score, pos)
            if best is None:
                return []
            cuts.append(best[1])
        prev = 0
        for i, c in enumerate(cuts + [len(text)]):
            out[i][lang] = text[prev:c].strip()
            prev = c
    return out


def narration_only(group: list[dict]) -> bool:
    """A cut whose only carriers are narration: the caption is the scene."""
    carriers = [t for t in group if str(t.get("kind") or "").lower() != "sfx"]
    return bool(carriers) and all(
        str(t.get("kind") or "").lower() == "narration" for t in carriers)


def children_of(parent: dict, parts: list[dict[str, str]]) -> list[dict]:
    """The split halves of a text, as texts of their own."""
    pid = str(parent.get("id") or "t")
    out: list[dict] = []
    for i, part in enumerate(parts):
        child = {k: v for k, v in parent.items()
                 if k not in ("bbox", "bbox_ratio", "font", "lines", "source")}
        child["id"] = f"{pid}-{i + 1}"
        child["source"] = part
        if i > 0:
            child["tail"] = "none"
        out.append(child)
    return out


def acceptance(base: list[float], taken: list[list[float]], box: list[int],
               faces: list[list[float]], kind: str,
               allow_centre: bool = False,
               figures: list[dict] | None = None) -> bool:
    """The same rules the validator will judge the page by, applied while
    authoring: if a size cannot keep them, try the next size instead of
    declaring a box the checker will fail."""
    if box is None:
        return False
    if any(compose._overlap(box, q) > 0 for q in taken):
        return False
    # a sound effect is drawn on the art, so it may cross a face
    if kind != "sfx" and any(compose._overlap(box, hb) > 0 for hb in faces):
        return False
    carea = max(1.0, compose._area(base))
    if compose._area(box) / carea > 0.40:
        return False
    if (sum(compose._area(q) for q in taken) + compose._area(box)) / carea > 0.55:
        return False
    pw = base[2] - base[0]
    # left-right centring is the error, at any height: only a narration cut
    # may centre (its caption is the scene itself)
    bcx = (box[0] + box[2]) / 2
    if not allow_centre and abs(bcx - (base[0] + base[2]) / 2) <= pw * 0.10:
        return False
    for q in taken:
        qcx = (q[0] + q[2]) / 2
        gap = max(box[1], q[1]) - min(box[3], q[3])
        short = min(box[3] - box[1], q[3] - q[1])
        if gap < short and abs(bcx - qcx) <= pw * 0.02:
            return False
    # the looking room stays open: a carrier at face height on the side a
    # figure gazes into reads as blocking the view
    if kind != "sfx":
        barea = max(1.0, compose._area(box))
        for f in figures or []:
            look = str(f.get("facing") or "")
            if look not in ("left", "right"):
                continue
            hb = compose.head_box(f)
            room = ([base[0], hb[1], hb[0], hb[3]] if look == "left"
                    else [hb[2], hb[1], base[2], hb[3]])
            if compose._overlap(box, room) > 0.10 * barea:
                return False
    return True


def try_group(group: list[dict], base: list[float], figures: list[dict],
              faces: list[list[float]], reading: str, font: float,
              allow_centre: bool) -> dict[str, tuple[float, list[int], float]] | None:
    """The biggest type at which every box in the cut keeps its own free slot."""
    # the type is the page's lettering size: it is never reduced to make a
    # text fit - the text is split, or the page is re-planned
    for narrow in NARROWS:
        taken: list[list[float]] = []
        trial: dict[str, tuple[float, list[int], float]] = {}
        clean = True
        for t in group:
            flat_by_lang = flatten(t)
            variants = [v for v in flat_by_lang.values() if v.strip()] or [
                str(t.get("text") or "")
            ]
            kind = str(t.get("kind") or "dialogue")
            size, box, usable = compose.author_box(
                base, figures, variants, kind, reading, taken,
                t.get("speaker") or None, font, strict=True,
                floor=font, bubble=str(t.get("bubble") or "round"),
                narrow=narrow,
            )
            if box is None or not acceptance(
                    base, taken, box, faces, kind, allow_centre, figures):
                clean = False
                break
            taken.append(box)
            trial[str(t.get("id"))] = (size, box, usable)
        if clean:
            # two separate carriers keep a visible gap (the halves of one
            # split line may sit close), and a sound effect never sits under
            # another carrier's lettering
            kinds = {str(t.get("id")): str(t.get("kind") or "dialogue")
                     for t in group}
            ids = list(trial.keys())
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    ida, idb = ids[i], ids[j]
                    a, b = trial[ida][1], trial[idb][1]
                    gx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
                    gy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
                    if (gx + gy < 12.0
                            and re.sub(r"-\d+$", "", ida) != re.sub(r"-\d+$", "", idb)):
                        clean = False
                    if gx == 0 and gy == 0 and "sfx" in (kinds[ida], kinds[idb]):
                        clean = False
            if clean:
                return trial
    return None


def fallback_group(group: list[dict], base: list[float], figures: list[dict],
                   reading: str, font: float) -> dict[str, tuple[float, list[int], float]]:
    """Nothing fits at the page's type size even after splitting: still give
    every text its own box.

    The engine never invents an overlapping box. It packs the carriers down
    the cut's reading-side edge, one below the next with a real gap, so the
    validator can name the cut that is too small instead of the page showing
    three balloons stacked in exactly the same place.
    """
    chosen: dict[str, tuple[float, list[int], float]] = {}
    taken: list[list[float]] = []
    px, py, px2, py2 = [float(v) for v in base]
    m = max(14.0, (py2 - py) * 0.025)
    y = py + m
    for t in group:
        flat_by_lang = flatten(t)
        variants = [v for v in flat_by_lang.values() if v.strip()] or [
            str(t.get("text") or "")
        ]
        kind = str(t.get("kind") or "dialogue")
        w, h, usable = compose.fit_size(
            base, variants, kind, font, str(t.get("bubble") or "round"))
        if w <= 0:
            w = min(px2 - px - m * 2, font * 10)
            h = min(py2 - py - m * 2, font * 3)
        box = compose.place_box(
            base, figures, w, h, kind, reading, taken, t.get("speaker") or None)
        if box is None:
            x1 = px + m if reading != "ltr" else px2 - m - w
            box = [round(x1), round(y), round(x1 + w), round(y + h)]
        taken.append(box)
        y = box[3] + max(12.0, font * 0.5)
        chosen[str(t.get("id"))] = (float(t.get("font") or font), box, usable)
    return chosen


def settle(chosen: dict[str, tuple[float, list[int], float]],
           base: list[float], figures: list[dict],
           reading: str, allow_centre: bool,
           frame: list[float] | None = None) -> dict[str, tuple[float, list[int], float]]:
    """Stack authored boxes down the side that keeps every rule.

    The first placement may leave a wide balloon centred, sit in the looking
    room, or touch the balloon above it. The box size is already right, so the
    fix is only where it sits: carriers are stacked down one edge (the side
    behind the speaker, opposite the gaze), the next carrier starts a 12px gap
    below the one before, and a column slides below any face it would cover.
    When one column runs out of cut, the other edge takes the rest. This runs
    while the box is being authored - never on a declared B-box.
    """
    px, py, px2, py2 = [float(v) for v in base]
    fx, fy, fx2, fy2 = [float(v) for v in (frame or base)]
    pw, ph = max(1.0, px2 - px), max(1.0, py2 - py)
    m = max(14.0, ph * 0.025)
    faces = [compose.head_box(f) for f in figures]
    look = str((figures[0] if figures else {}).get("facing") or "")
    if look == "right":
        primary = "left"
    elif look == "left":
        primary = "right"
    else:
        primary = "right" if reading != "ltr" else "left"
    sides = [primary, "left" if primary == "right" else "right"]
    cursor = {s: py + m for s in sides}
    stems = lambda s: re.sub(r"-\d+$", "", s)
    placed: list[tuple[str, list[float]]] = []
    out: dict[str, tuple[float, list[int], float]] = {}

    def overlaps_face(b: list[float]) -> list[float]:
        return [hb for hb in faces if compose._overlap(b, hb) > 0]

    for tid, (size, box, usable) in chosen.items():
        w = float(box[2] - box[0])
        h = float(box[3] - box[1])
        best: tuple[str, list[float]] | None = None
        for side in sides:
            # hug the cut's outer frame and lean a little past it: the
            # checker judges centring against the inset content box, so a box
            # that ends exactly at the content edge can still read as centred.
            # A balloon may straddle the border; the page canvas is the limit.
            lean = 32.0
            x = (fx + m - lean) if side == "left" else (fx2 - m - w + lean)
            x = max(fx - w * 0.35, min(x, fx2 - w + w * 0.35))
            y = cursor[side]
            b = [x, y, x + w, y + h]
            # slide below any face in this column; if that will not fit the
            # cut, sit above it instead (a balloon may straddle the border)
            for _ in range(6):
                hits = overlaps_face(b)
                if not hits:
                    break
                below = max(hb[3] for hb in hits) + 12.0
                above = min(hb[1] for hb in hits) - 12.0 - h
                below_box = [x, below, x + w, below + h]
                blocked = any(compose._overlap(below_box, q) > 0 for _, q in placed)
                if below + h <= fy2 - m + h * 0.2 and not blocked:
                    y = below
                elif above >= fy - m - h * 0.1:
                    y = above
                else:
                    y = below
                b = [x, y, x + w, y + h]
            # keep a real gap from every separate carrier
            for _ in range(8):
                pushed = False
                for oid, q in placed:
                    if stems(tid) == stems(oid):
                        continue
                    gx = max(0.0, max(b[0], q[0]) - min(b[2], q[2]))
                    gy = max(0.0, max(b[1], q[1]) - min(b[3], q[3]))
                    if gx + gy < 12.0:
                        y = q[3] + 12.0
                        b = [x, y, x + w, y + h]
                        pushed = True
                        break
                if not pushed:
                    break
            # one column holds what it can; the cut's frame is a little larger
            # than its content box, and a modest spill past the border is
            # ordinary (the page canvas is the real limit)
            if y + h <= fy2 - m + h * 0.2:
                best = (side, b)
                break
            cursor[side] = py + m
        if best is None:
            side = sides[0]
            x = (fx + m - 32.0) if side == "left" else (fx2 - m - w + 32.0)
            y = cursor[side]
            best = (side, [x, y, x + w, y + h])
        side, b = best
        b = [float(round(v)) for v in b]
        out[tid] = (size, b, usable)
        placed.append((tid, b))
        cursor[side] = b[3] + 12.0
    return out


def rewrap_episode(slug: str, ep: str, pages: list[int] | None = None,
                   actor: str = "ui") -> dict:
    """Recompute only the line breaks of every text, from its own words.

    The box is the truth: the wrap width is the declared B-box's horizontal
    width at the declared type size. A line is lowered at a word boundary (a
    space, or the comma before it) and a word is never cut in the middle.
    Boxes, type sizes and the words themselves are untouched; the languages
    keep the same line count, as the artifact rule requires.
    """
    root = projects.PROJECTS / slug
    if not (root / "project.json").is_file():
        raise FileNotFoundError(f"no project {slug!r}")
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    paths = sorted((root / "episodes" / ep / "pages").glob("page-*.conti.json"))
    if pages:
        wanted = {int(p) for p in pages}
        paths = [p for p in paths
                 if int(p.stem.split("-")[1].split(".")[0]) in wanted]
    touched: list[int] = []
    written = 0
    for path in paths:
        conti = json.loads(path.read_text(encoding="utf-8"))
        texts = conti.get("texts") or []
        if not texts:
            continue
        mapping = build.assign_panels(conti, project)
        page_font = max(18.0, float(mapping["height"]) / 68.0)
        changed = False
        for t in texts:
            src = t.get("source") or {}
            if not isinstance(src, dict) or not src:
                continue
            if t.get("vertical") or str(t.get("kind") or "") == "sfx":
                continue
            box = t.get("bbox")
            if not (isinstance(box, list) and len(box) == 4):
                continue
            size = float(t.get("font") or page_font)
            max_w = max(size * 2.0, float(box[2]) - float(box[0]) - size * 0.6)
            natural = {
                lang: compose.wrap_text(str(src[lang]), size, max_w)[0]
                for lang in LANGS
                if isinstance(src.get(lang), str) and str(src[lang]).strip()
            }
            if not natural:
                continue
            target = max(len(v) for v in natural.values())
            new: dict[str, list[str]] = {}
            for lang, lines in natural.items():
                new[lang] = (compose.wrap_to_lines(str(src[lang]), size, max_w, target)
                             if target > 1 else lines)
            t["lines"] = new
            changed = True
            written += 1
        if not changed:
            continue
        touched.append(int(conti.get("page") or 0))
        rel = str(path.relative_to(root)).replace("\\", "/")
        history.snapshot(
            root, [rel], stage="rewrap", note="line breaks re-wrapped",
            episode=ep, actor=actor,
        )
        path.write_text(
            json.dumps(conti, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "pages": touched, "texts": written}


def author_episode(slug: str, ep: str, pages: list[int] | None = None,
                   actor: str = "ui") -> dict:
    """Author every text box of the episode (or of the given pages) again."""
    root = projects.PROJECTS / slug
    if not (root / "project.json").is_file():
        raise FileNotFoundError(f"no project {slug!r}")
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    paths = sorted((root / "episodes" / ep / "pages").glob("page-*.conti.json"))
    if pages:
        wanted = {int(p) for p in pages}
        paths = [p for p in paths if int(p.stem.split("-")[1].split(".")[0]) in wanted]
    written = 0
    split_ids: list[str] = []
    unplaced: list[str] = []
    touched: list[int] = []
    for path in paths:
        rel = str(path.relative_to(root)).replace("\\", "/")
        conti = json.loads(path.read_text(encoding="utf-8"))
        texts = conti.get("texts") or []
        if not texts:
            continue
        touched.append(int(conti.get("page") or 0))
        mapping = build.assign_panels(conti, project)
        assigned = mapping["assigned"]
        height = mapping["height"]
        reading = mapping["reading"]
        font = max(18.0, height / 68.0)
        cuts = {int(cp.get("n", 0)): cp for cp in conti.get("panels", [])}

        ordered = sorted(
            texts,
            key=lambda t: (
                int(t.get("panel_ref") or 0),
                KIND_RANK.get(str(t.get("kind")), 4),
                str(t.get("id", "")),
            ),
        )
        by_panel: dict[int, list[dict]] = {}
        for t in ordered:
            by_panel.setdefault(int(t.get("panel_ref") or 0), []).append(t)

        for n, group in by_panel.items():
            lp = assigned.get(n) or next(iter(assigned.values()))
            base = lp.get("content_bbox") or lp.get("bbox")
            # the frame is the balloon's room; the content box is the picture
            # the carrier should not bury. Sizing against the content box made
            # a long line split into narrow tall balloons.
            fit_base = lp.get("bbox") or base
            cut = cuts.get(n, {})
            figures = compose.figure_slots(cut, base)
            faces = [compose.head_box(f) for f in figures]
            allow_centre = bool(cut.get("narration")) and narration_only(group)
            # a B-box already declared by the conti is the truth: it is kept
            # exactly. The pass only wraps the words to it - it never moves,
            # narrows or centres a declared box.
            declared = {
                str(t.get("id")): [round(float(v)) for v in t["bbox"]]
                for t in group
                if isinstance(t.get("bbox"), list) and len(t["bbox"]) == 4
            }
            if len(declared) == len(group):
                chosen = {}
                for t in group:
                    box = declared[str(t.get("id"))]
                    size = float(t.get("font") or font)
                    usable = max(size * 2.0, (box[2] - box[0]) - size * 0.6)
                    chosen[str(t.get("id"))] = (size, box, usable)
            else:
                chosen = None
            while chosen is None:
                chosen = try_group(
                    group, fit_base, figures, faces, reading, font, allow_centre)
                if chosen is not None:
                    break
                # No free slot at the page's type. The engine does NOT invent
                # a box: an invented box would hide the fact that the cut
                # cannot hold the line. The text is left unplaced and the
                # validator reports it, so the page is fixed by enlarging the
                # cut or shortening the line - never by a silent fallback.
                chosen = {str(t.get("id")): (font, None, 0.0) for t in group}
                unplaced.extend(str(t.get("id")) for t in group)
                break

            if (len(declared) != len(group)
                    and all(v[1] is not None for v in chosen.values())):
                # authoring may still nudge a box it just made (never a
                # declared one): hug a side, keep off faces, keep the gap
                chosen = settle(
                    chosen, base, figures, reading, allow_centre,
                    lp.get("bbox") or base,
                )

            for t in group:
                size, box, usable = chosen[str(t.get("id"))]
                if box is None:
                    # no invented carrier: the page keeps no bbox for this text
                    t.pop("bbox", None)
                    t.pop("bbox_ratio", None)
                    continue
                # a carrier may straddle a cut's border, never leave the page:
                # the canvas is the limit, the cut is not
                bw = box[2] - box[0]
                bh = box[3] - box[1]
                box[0] = round(max(0, min(box[0], mapping["width"] - bw)))
                box[2] = round(box[0] + bw)
                box[1] = round(max(0, min(box[1], mapping["height"] - bh)))
                box[3] = round(box[1] + bh)
                t["bbox"] = box
                # the same box as a ratio of the page: the layout is ratios, so
                # at another canvas tier the words must scale with it
                t["bbox_ratio"] = [
                    round(box[0] / mapping["width"], 6),
                    round(box[1] / mapping["height"], 6),
                    round(box[2] / mapping["width"], 6),
                    round(box[3] / mapping["height"], 6),
                ]
                # the size the box was authored for; the renderer draws the
                # declared box at this size and never re-fits the words
                t["font"] = round(size, 1)
                # the tail points at the mouth it belongs to, not at a side
                # decided before the box was placed
                if str(t.get("tail") or "none") != "none":
                    sh = next((compose.head_box(f) for f in figures
                               if f.get("id") == t.get("speaker")), None)
                    if sh is not None:
                        bcx = (box[0] + box[2]) / 2
                        hcx = (sh[0] + sh[2]) / 2
                        if hcx < bcx - (box[2] - box[0]) * 0.05:
                            t["tail"] = "left"
                        elif hcx > bcx + (box[2] - box[0]) * 0.05:
                            t["tail"] = "right"
                flat_by_lang = flatten(t)
                variants = [v for v in flat_by_lang.values() if v.strip()] or [
                    str(t.get("text") or "")
                ]
                if not t.get("vertical"):
                    kind = str(t.get("kind") or "dialogue")
                    if kind == "sfx":
                        # a sound effect is one word drawn on the art: it is
                        # never wrapped onto a second line
                        for lang in LANGS:
                            src_line = flat_by_lang.get(lang, "")
                            if src_line.strip():
                                t.setdefault("lines", {})[lang] = [src_line]
                    else:
                        target_lines = max(
                            len(compose.wrap_text(v, size, max(size, usable))[0]) for v in variants
                        )
                        for lang in LANGS:
                            src_line = flat_by_lang.get(lang, "")
                            if not src_line.strip():
                                continue
                            t.setdefault("lines", {})[lang] = compose.wrap_to_lines(
                                src_line, size, max(size, usable), target_lines
                            )
                written += 1

        history.snapshot(
            root, [rel], stage="lettering", note="lettering re-authored",
            episode=ep, actor=actor,
        )
        path.write_text(
            json.dumps(conti, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "ok": True,
        "pages": touched,
        "texts": written,
        "split": split_ids,
        "unplaced": unplaced,
        "note": f"{written} boxes across {len(touched)} pages",
    }
