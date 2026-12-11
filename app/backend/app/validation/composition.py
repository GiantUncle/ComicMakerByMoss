"""Composition rules: dominance, rhythm, page-type fit, reading flow."""

from __future__ import annotations

from .. import units
from ..stages import build, compose
from .issues import area, issue, overlap as _overlap
from .layout import focus_shape_problems

# One pixel at the M tier, expressed as a page ratio: the old placement
# tolerances were "1px", which is this share of the page.
TOL = 0.001


def _diegetic_box(synth: list[float], texts: list[dict] | None) -> list[float] | None:
    """The box of a sign/title that sits ON the object, if one does.

    Diegetic lettering - the words on a shop sign, a phone screen's own
    alert - is not a carrier floating over the subject; it IS part of the
    subject the reader must look at. When such a text lies mostly inside
    the synthetic object box, the text's own box is the object box: one
    entity, counted once, at the position the reader actually reads it.
    """
    best: list[float] | None = None
    best_r = 0.5
    for t in texts or []:
        if str(t.get("kind") or "").lower() not in ("sign", "title"):
            continue
        tb = t.get("bbox")
        if not (isinstance(tb, list) and len(tb) == 4):
            continue
        box = [float(v) for v in tb]
        a = area(box)
        if a <= 0:
            continue
        r = _overlap(box, synth) / a
        if r > best_r:
            best, best_r = box, r
    return best


def _outside_pieces(box: list[float], outer: list[float]) -> list[list[float]]:
    """The parts of `box` lying outside `outer`, as up to four strips."""
    x1, y1, x2, y2 = [float(v) for v in box]
    ox1, oy1, ox2, oy2 = [float(v) for v in outer]
    pieces: list[list[float]] = []
    if x1 < ox1:
        pieces.append([x1, y1, ox1, y2])
    if x2 > ox2:
        pieces.append([ox2, y1, x2, y2])
    mx1, mx2 = max(x1, ox1), min(x2, ox2)
    if y1 < oy1:
        pieces.append([mx1, y1, mx2, oy1])
    if y2 > oy2:
        pieces.append([mx1, oy2, mx2, y2])
    return [p for p in pieces if area(p) > 0]


def _union_area(rects: list[list[float]]) -> float:
    """Exact union area by coordinate compression (few boxes, page ratios)."""
    rects = [r for r in rects if area(r) > 0]
    if not rects:
        return 0.0
    xs = sorted({r[0] for r in rects} | {r[2] for r in rects})
    ys = sorted({r[1] for r in rects} | {r[3] for r in rects})
    total = 0.0
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            cx, cy = (xs[i] + xs[i + 1]) / 2, (ys[j] + ys[j + 1]) / 2
            if any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in rects):
                total += (xs[i + 1] - xs[i]) * (ys[j + 1] - ys[j])
    return total


def _object_box(cut: dict, bb: list[float],
                texts: list[dict] | None = None) -> list[float] | None:
    """The object marker inside a cut, as a page-ratio box.

    The caps are the old pixel canon expressed as page ratios (220/160 px wide
    and tall on the M canvas, 90/70 px minimum), so the migration does not
    shift the marker's physical size. When the cut's texts (if given) carry
    diegetic lettering on the object, that text's box replaces the synthetic
    marker: the words are part of the object, not a second entity over it.
    """
    x1, y1, x2, y2 = [float(v) for v in bb]
    cw, chh = x2 - x1, y2 - y1
    ow = min(220.0 / 992.0, max(90.0 / 992.0, cw * 0.4))
    oh = min(160.0 / 1408.0, max(70.0 / 1408.0, chh * 0.45))
    scale = max(0.1, float(cut.get("object_scale") or 1))
    ow *= scale
    oh *= scale
    # the object is movable: object_at names where in the cut it sits
    # (left/right/top/bottom/center); the lettering then keeps clear of the
    # box wherever it is, instead of the object being pinned to the middle.
    _POS = {"left": (0.28, 0.5), "right": (0.72, 0.5),
            "top": (0.5, 0.28), "bottom": (0.5, 0.72)}
    fx, fy = _POS.get(str(cut.get("object_at") or "center"), (0.5, 0.5))
    cx = x1 + cw * fx
    cy = y1 + chh * fy
    if ow < cw:
        cx = min(max(cx, x1 + ow / 2), x2 - ow / 2)
    if oh < chh:
        cy = min(max(cy, y1 + oh / 2), y2 - oh / 2)
    box = [cx - ow / 2, cy - oh / 2, cx + ow / 2, cy + oh / 2]
    return _diegetic_box(box, texts) or box


def composition_issues(conti: dict, project: dict) -> list[dict]:
    """The page's visual rhythm: balance, a readable row, and the row reset.

    A cut is not a list of boxes on one line. The mass must sit on both sides
    of the cut, three or more entities on one horizontal line need a central
    object large enough to anchor the row, a character on the outer edge may
    not look out of the page without a declared intent, consecutive cuts may
    not repeat the same rhythm, and a new horizontal row starts at the reading
    side again - RTL after a cut ends on the left, the line to the next cut
    goes right, not left.
    """
    out: list[dict] = []
    mapping = build.assign_panels(conti, project)
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    reading = (conti.get("layout") or {}).get("reading") or \
        project.get("reading_direction", "rtl")
    rtl = reading != "ltr"
    page = conti.get("page", "?")

    kind_rank = {"narration": 0, "sfx": 1, "thought": 2, "dialogue": 3}
    texts_by_cut: dict[int, list[dict]] = {}
    for t in conti.get("texts", []):
        n = int(t.get("panel_ref") or 0)
        texts_by_cut.setdefault(n, []).append(t)
    for entries in texts_by_cut.values():
        entries.sort(key=lambda t: (
            kind_rank.get(str(t.get("kind")), 4), str(t.get("id", ""))))

    per_cut: dict[int, dict] = {}
    for n, cut in cuts.items():
        lp = mapping["assigned"].get(n)
        if lp is None:
            continue
        bb = [float(v) for v in (lp.get("content_bbox") or lp.get("bbox"))]
        x1, y1, x2, y2 = bb
        cw, chh = x2 - x1, y2 - y1
        if cw <= 0 or chh <= 0:
            continue
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        figs = compose.figure_slots(cut, bb, reading)
        heads = {f["id"]: compose.head_box(f) for f in figs}
        mine = texts_by_cut.get(n, [])
        used_h: set[str] = set()
        used_t: set[str] = set()
        nodes: list[tuple[float, float, str, list[float], str]] = []

        is_object = (cut.get("object_at") not in (None, "", "outside")
                     or (str(cut.get("shot")) == "insert"
                         and not cut.get("characters")))
        if is_object:
            box = _object_box(cut, bb, mine)
            nodes.append((cx, cy, "물건", box, "marker"))
            # diegetic lettering on the object IS the marker (its box came
            # back from _object_box): count it once, as the object, not
            # again as a separate carrier over it
            for t in mine:
                tb = t.get("bbox")
                if (str(t.get("kind") or "").lower() in ("sign", "title")
                        and isinstance(tb, list) and len(tb) == 4
                        and [float(v) for v in tb] == list(box)):
                    used_t.add(str(t.get("id")))
        elif cut.get("bg") and not cut.get("characters") \
                and str(cut.get("shot")) != "insert":
            nodes.append((cx, y1 + chh * 0.15, "배경",
                          [cx - 0.034, y1 + chh * 0.15 - 0.008,
                           cx + 0.034, y1 + chh * 0.15 + 0.008], "bg"))

        def add_text(t: dict) -> None:
            box = t.get("bbox")
            if isinstance(box, list) and len(box) == 4:
                b = [float(v) for v in box]
                nodes.append(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2,
                              str(t.get("id")), b, "text"))
                used_t.add(str(t.get("id")))

        def add_figure(cid: str) -> None:
            hb = heads.get(cid)
            if hb is None:
                return
            used_h.add(cid)
            nodes.append(((hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2,
                          "인물:" + cid, hb, "figure"))

        for b in cut.get("beats") or []:
            b = str(b)
            if b == "text":
                nxt = next((t for t in mine
                            if str(t.get("id")) not in used_t), None)
                if nxt is not None:
                    add_text(nxt)
            elif b in heads and b not in used_h:
                add_figure(b)
        for t in mine:
            tid = str(t.get("id"))
            sp = str(t.get("speaker") or "")
            if not sp or tid in used_t or sp not in heads:
                continue
            if sp not in used_h:
                add_figure(sp)
            add_text(t)
        for cid in [str(c) for c in cut.get("characters") or []]:
            if cid not in used_h:
                add_figure(cid)
        for t in mine:
            if str(t.get("id")) not in used_t:
                add_text(t)

        if not nodes:
            continue

        first, last = nodes[0], nodes[-1]
        # start/end describe the LETTERING sequence inside the cut: figures and
        # markers are anchors, not carriers. The START side applies to the first
        # carrier even when the cut carries only one - it is the first thing the
        # eye meets in that cut, so it must begin on the reading side. The END
        # side only has meaning when two carriers share a row.
        text_nodes = [x for x in nodes if x[4] == "text"]
        head_text = text_nodes[0] if text_nodes else None
        tail_text = text_nodes[-1] if text_nodes else None
        same_row = bool(
            head_text and tail_text
            and len(text_nodes) >= 2
            and abs(head_text[1] - tail_text[1]) < chh * 0.25)
        if head_text is not None:
            if rtl:
                start_ok = head_text[0] >= cx - TOL
                end_ok = tail_text[0] <= cx + TOL
            else:
                start_ok = head_text[0] <= cx + TOL
                end_ok = tail_text[0] >= cx - TOL
            if not start_ok:
                out.append(issue(
                    "error", "flow.cut-start-side", f"page {page} panel {n}",
                    "the cut's first carrier starts on the left half - RTL "
                    "starts on the right (LTR on the left), so the first "
                    "carrier must sit on that side"))
            if len(text_nodes) >= 2 and same_row and not end_ok:
                out.append(issue(
                    "error", "flow.cut-end-side", f"page {page} panel {n}",
                    "the cut's last carrier ends on the right half - the last "
                    "carrier must end on the left half so the next row can "
                    "start on the right"))

        # balance: the mass must exist on both sides of the cut
        boxes: list[list[float]] = []
        seen: set[tuple] = set()
        for x, y, label, box, kind in nodes:
            if kind == "bg":
                continue
            key = (label, tuple(round(v, 6) for v in box))
            if key in seen:
                continue
            seen.add(key)
            boxes.append(box)
        left = right = 0.0
        for b in boxes:
            ix1, iy1 = max(b[0], x1), max(b[1], y1)
            ix2, iy2 = min(b[2], x2), min(b[3], y2)
            if ix2 <= ix1 or iy2 <= iy1:
                continue
            lw = max(0.0, min(ix2, cx) - ix1)
            rw = max(0.0, ix2 - max(ix1, cx))
            left += lw * (iy2 - iy1)
            right += rw * (iy2 - iy1)
        total = left + right
        centre_x = [b[0] / 2 + b[2] / 2 for b in boxes]
        # a single face fills one side by nature; the two-sided rule is for a
        # cut where two figures (or a figure and its object) share the frame
        judge_side = len(figs) >= 2 or is_object
        one_side = (judge_side and len(boxes) >= 2
                    and (min(centre_x) > cx or max(centre_x) < cx))
        if judge_side and (one_side or (total > 0 and len(boxes) >= 2
                                        and min(left, right) / total < 0.18)):
            side = "right" if right >= left else "left"
            if one_side:
                why = (f"every entity's centre sits on the {side} half - the "
                       "other side has no subject")
            else:
                share = (1 - min(left, right) / total) if total > 0 else 1.0
                why = (f"the cut's mass is {share:.0%} on the {side} - the "
                       "other side is too empty")
            out.append(issue(
                "error", "comp.one-sided", f"page {page} panel {n}",
                f"{why}; move a figure or a carrier across"))

        # an object and a figure staged on top of each other is not a two-shot:
        # the object marker and the body must be visibly separate
        obj_box = next((b for _x, _y, label, b, _k in nodes if label == "물건"), None)
        if obj_box:
            for f in figs:
                body = [f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]]
                hit = _overlap(obj_box, body)
                if hit > 0.10 * min(area(obj_box), area(body)):
                    out.append(issue(
                        "error", "comp.object-figure-overlap",
                        f"page {page} panel {n}",
                        f"the object covers {f['id']}'s body — keep the object "
                        "and the figure in separate areas of the cut"))

        # a row of three or more on one line needs a central object that
        # actually fills the cut, or the row is a flat strip
        flat = False
        if len(boxes) >= 3:
            ys = [(b[1] + b[3]) / 2 for b in boxes]
            flat = max(ys) - min(ys) <= chh * 0.12
        if flat:
            obj_area = 0.0
            for x, y, label, box, kind in nodes:
                if label == "물건":
                    obj_area = max(obj_area,
                                   (box[2] - box[0]) * (box[3] - box[1]))
            if obj_area < 0.30 * cw * chh:
                out.append(issue(
                    "error", "comp.flat-row", f"page {page} panel {n}",
                    "the entities sit on one horizontal line and no object "
                    "fills the cut - stagger them into a V/diagonal, or enlarge "
                    "the object (`object_scale`) so it anchors the row"))

        # an outer-edge character looking out of the page is only allowed when
        # the cut declares the intent (recollection, looking away, ...)
        for f in figs:
            hb = heads[f["id"]]
            frac = ((hb[0] + hb[2]) / 2 - x1) / cw
            outward = ((rtl and frac > 0.75 and f.get("facing") == "right")
                       or ((not rtl) and frac < 0.25
                           and f.get("facing") == "left"))
            if outward and not str(cut.get("intent") or "").strip():
                out.append(issue(
                    "error", "character.looks-away",
                    f"page {page} panel {n}",
                    f"{f['id']} sits on the outer edge and looks out of the "
                    "page - centre the figure or declare the intent "
                    "(`intent`) for a recollection/looking-away beat"))

        side = ("L" if left > right * 1.8
                else "R" if right > left * 1.8 else "C")
        band = int(cy * 3)
        per_cut[n] = {"bb": bb, "nodes": nodes, "sig": (side, flat, band),
                      "outer": [float(v) for v in (lp.get("bbox") or bb)],
                      "figs": figs}

    # the page as a whole: head SCALE, not face position. What a cut shows is
    # decided by how much of the frame the head fills: a close-up head is a
    # large share of its cut, a full-body figure a small one. A page whose
    # heads all fill the same share is the same shot repeated, however the
    # boxes are spread - the reference alternates large and small heads.
    page_w = float(mapping.get("width") or 1.0)
    head_rows: list[dict] = []
    for n, cut in cuts.items():
        lp = mapping["assigned"].get(n)
        if lp is None:
            continue
        bb = [float(v) for v in (lp.get("content_bbox") or lp.get("bbox"))]
        cut_h = max(1e-6, bb[3] - bb[1])
        for f in compose.figure_slots(cut, bb, reading):
            # the RULE measures the head, not the face region: `head_box` is the
            # eyes/nose/mouth area (0.575 of the skull) and would make the L
            # class unreachable. The head's diameter is the slot's head size.
            hb = compose.head_box(f)
            head_d = float(f["w"]) * compose.HEAD_OF_BODY
            frac = (head_d / units.PAGE_ASPECT) / cut_h
            head_rows.append({
                "id": str(f["id"]), "panel": n, "frac": frac,
                "cx": (hb[0] + hb[2]) / 2,
            })

    def scale_of(frac: float) -> str:
        return "L" if frac >= 0.45 else "M" if frac >= 0.22 else "S"

    if len(head_rows) >= 3:
        classes = [scale_of(r["frac"]) for r in head_rows]
        if len(set(classes)) == 1:
            out.append(issue(
                "error", "page.head-scale-flat", f"page {page}",
                f"every head fills {min(r['frac'] for r in head_rows):.0%}-"
                f"{max(r['frac'] for r in head_rows):.0%} of its cut height "
                f"({classes[0]}) - the page repeats one zoom; vary close-up / "
                "medium / wide so it has both a large face and small figures"))
        big = [r for r in head_rows if scale_of(r["frac"]) in ("L", "M")]
        if len(big) >= 2:
            third = lambda cx: 0 if cx < page_w / 3 else \
                1 if cx < page_w * 2 / 3 else 2
            names = ("left", "centre", "right")
            where = {third(r["cx"]) for r in big}
            if len(where) == 1:
                out.append(issue(
                    "error", "page.head-scale-spread", f"page {page}",
                    f"{len(big)} large faces all sit in the "
                    f"{names[where.pop()]} third - put the large faces on "
                    "different sides and keep the small figures elsewhere"))
    carrier_cx = []
    for t in conti.get("texts", []):
        b = t.get("bbox")
        if (isinstance(b, list) and len(b) == 4
                and str(t.get("kind")) != "sfx"):
            carrier_cx.append((float(b[0]) + float(b[2])) / 2)
    if len(carrier_cx) >= 3:
        spread = max(carrier_cx) - min(carrier_cx)
        if spread < 0.30:
            out.append(issue(
                "error", "page.clustered-carriers", f"page {page}",
                f"{len(carrier_cx)} carriers sit within {spread:.0%} of the "
                "page width - spread the balloons across the page"))

    # a new horizontal row resets to the reading side: after a cut ends on the
    # left, the line to the next row must go right (LTR: left), never continue
    order = sorted(per_cut)
    for a, b in zip(order, order[1:]):
        A, B = per_cut[a], per_cut[b]
        abb, bbb = A["bb"], B["bb"]
        ach = abb[3] - abb[1]
        if bbb[1] < abb[3] - 0.05 * ach:
            continue  # beside, not a new row
        overlap = min(abb[2], bbb[2]) - max(abb[0], bbb[0])
        if overlap < 0.5 * min(abb[2] - abb[0], bbb[2] - bbb[0]):
            continue
        last_text = [x for x in A["nodes"] if x[4] == "text"]
        first_text = [x for x in B["nodes"] if x[4] == "text"]
        if not last_text or not first_text:
            continue
        last, first = last_text[-1], first_text[0]
        dx = first[0] - last[0]
        if (rtl and dx <= 0) or ((not rtl) and dx >= 0):
            out.append(issue(
                "error", "flow.cut-transition", f"page {page} cut {a}->{b}",
                "the line to the next row goes back against the reset - a new "
                "row starts on the right (RTL) / left (LTR), so the link must "
                "move to that side, not continue across"))

    # page-level reading order: the per-cut checks above cannot see across a
    # gutter. Read the whole page in cut order (every carrier, not only
    # dialogue) and reject a later carrier that sits entirely to the right of
    # the one before it in the same row (RTL), or entirely above it after a row
    # break. That is the layout reading backwards.
    seq: list[tuple[int, list[float], str]] = []
    for t in conti.get("texts", []):
        n = int(t.get("panel_ref") or 0)
        b = t.get("bbox")
        if n in per_cut and isinstance(b, list) and len(b) == 4:
            seq.append((n, [float(v) for v in b], str(t.get("id"))))
    seq.sort(key=lambda s: s[0])          # stable: keeps the conti's own order
    for (na, A, ia), (nb, B, ib) in zip(seq, seq[1:]):
        if na == nb:
            continue
        pa, pb2 = per_cut[na]["bb"], per_cut[nb]["bb"]
        new_row = pb2[1] >= pa[3] - 0.05 * (pa[3] - pa[1])
        if new_row:
            if B[3] <= A[1] + TOL:
                out.append(issue(
                    "error", "flow.up", ib,
                    f"the page reads cut {na} then cut {nb}, but {ib} sits "
                    "entirely above the carrier before it - the eye goes back "
                    "up the page; place it lower than the previous carrier"))
        elif rtl and B[0] >= A[2] - TOL:
            out.append(issue(
                "error", "flow.reversed", ib,
                f"the page reads cut {na} then cut {nb} (right to left), but "
                f"{ib} sits to the right of the carrier before it - the "
                "lettering runs backwards against the reading direction"))
        elif (not rtl) and B[2] <= A[0] + TOL:
            out.append(issue(
                "error", "flow.reversed", ib,
                f"the page reads cut {na} then cut {nb} (left to right), but "
                f"{ib} sits to the left of the carrier before it - the "
                "lettering runs backwards against the reading direction"))

    # panel breakout: a DECLARED figure may cross its own frame into the
    # neighbouring EMPTY space (emphasis, entrance, motion toward the
    # reader) - never over another figure or lettering, never crowded,
    # head stays in its own cut, at most two on a page. The direction is
    # derived from where the body box crosses the frame, never declared.
    breakouts = [(n, f) for n in sorted(per_cut)
                 for f in per_cut[n].get("figs", []) if f.get("breakout")]
    if len(breakouts) > 2:
        out.append(issue(
            "error", "character.breakout-too-many", f"page {page}",
            f"{len(breakouts)} figures break out of their panels - at most "
            "two per page, or the reading order dissolves"))
    for n, f in breakouts:
        outer = per_cut[n]["outer"]
        body = [f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]]
        pieces = _outside_pieces(body, outer)
        if not pieces:
            continue
        head = compose.head_box(f)
        hcx, hcy = (head[0] + head[2]) / 2, (head[1] + head[3]) / 2
        if not (outer[0] <= hcx <= outer[2] and outer[1] <= hcy <= outer[3]):
            out.append(issue(
                "error", "character.breakout-invades", f"page {page} panel {n}",
                f"{f['id']}'s head leaves its own cut while breaking out - "
                "the body may cross the frame, the head stays home"))
        enemies: list[tuple[str, list[float]]] = []
        for m, pc in per_cut.items():
            if m == n:
                continue
            for g in pc.get("figs", []):
                enemies.append((f"panel {m}'s {g['id']}",
                                [g["x"], g["y"], g["x"] + g["w"], g["y"] + g["h"]]))
            for t in texts_by_cut.get(m, []):
                tb = t.get("bbox")
                if isinstance(tb, list) and len(tb) == 4:
                    enemies.append((str(t.get("id")), [float(v) for v in tb]))
        hit: str | None = None
        covered: list[list[float]] = []
        for piece in pieces:
            for label, eb in enemies:
                if _overlap(piece, eb) > 1e-9:
                    if hit is None:
                        hit = label
                    covered.append([max(piece[0], eb[0]), max(piece[1], eb[1]),
                                    min(piece[2], eb[2]), min(piece[3], eb[3])])
        if hit:
            out.append(issue(
                "error", "character.breakout-invades", f"page {page} panel {n}",
                f"{f['id']} breaks out over {hit} - a breakout may cross "
                "into empty space only, never over another figure or lettering"))
        total_out = sum(area(p) for p in pieces)
        share = _union_area(covered) / total_out if total_out > 0 else 0.0
        if share > 0.10:
            out.append(issue(
                "error", "character.breakout-crowded", f"page {page} panel {n}",
                f"{f['id']}'s breakout region is {share:.0%} covered by other "
                "elements - break out into empty space (at most 10%)"))

    # the same side/row rhythm twice in a row is a flat page
    for a, b in zip(order, order[1:]):
        if per_cut[a]["sig"] == per_cut[b]["sig"]:
            side, flat, _band = per_cut[a]["sig"]
            if side != "C" or flat:
                out.append(issue(
                    "error", "comp.repeated-rhythm",
                    f"page {page} cut {a}->{b}",
                    "these two cuts repeat the same side/row rhythm - vary the "
                    "composition (the page must not read as the same strip "
                    "twice)"))
    return out




def page_balance_issues(conti: dict, project: dict) -> list[dict]:
    """Where the page's mass actually sits — by area, not by count.

    Every entity (a figure's body, an object, a text box) contributes its
    clipped area. A band that holds most of that area while another holds
    almost none is a page the eye cannot travel through, however many items
    each band lists. Two small balloons and one large balloon are judged by
    the same measure: area.
    """
    out: list[dict] = []
    page = conti.get("page", "?")
    width, height = 1.0, 1.0
    mapping = build.assign_panels(conti, project)
    reading = (conti.get("layout") or {}).get("reading") or \
        project.get("reading_direction", "rtl")
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    boxes: list[list[float]] = []
    obj_boxes: set[tuple[float, ...]] = set()
    for n, lp in mapping["assigned"].items():
        cut = cuts.get(n, {})
        bb = [float(v) for v in (lp.get("content_bbox") or lp.get("bbox"))]
        for f in compose.figure_slots(cut, bb, reading):
            boxes.append([f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]])
        is_object = (cut.get("object_at") not in (None, "", "outside")
                     or (str(cut.get("shot")) == "insert" and not cut.get("characters")))
        if is_object:
            ob = _object_box(cut, bb, [t for t in conti.get("texts", [])
                                       if int(t.get("panel_ref") or 0) == n])
            if ob:
                boxes.append(ob)
                obj_boxes.add(tuple(round(float(v), 6) for v in ob))
    for t in conti.get("texts", []):
        b = t.get("bbox")
        if isinstance(b, list) and len(b) == 4:
            # diegetic lettering already counted as its object above
            if (str(t.get("kind") or "").lower() in ("sign", "title")
                    and tuple(round(float(v), 6) for v in b) in obj_boxes):
                continue
            boxes.append([float(v) for v in b])
    if not boxes:
        return out

    def clipped(box: list[float]) -> list[float]:
        return [max(0.0, box[0]), max(0.0, box[1]),
                min(width, box[2]), min(height, box[3])]

    def area(box: list[float]) -> float:
        return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])

    boxes = [b for b in (clipped(x) for x in boxes) if area(b) > 0]
    total = sum(area(b) for b in boxes)
    if total <= 0:
        return out

    def band_weights(edges: list[tuple[float, float, float, float]]) -> list[float]:
        weights = []
        for (x1, y1, x2, y2) in edges:
            w = 0.0
            for b in boxes:
                ix = max(0.0, min(b[2], x2) - max(b[0], x1))
                iy = max(0.0, min(b[3], y2) - max(b[1], y1))
                w += ix * iy
            weights.append(w / total)
        return weights

    thirds = band_weights([
        (0, 0, width, height / 3),
        (0, height / 3, width, height * 2 / 3),
        (0, height * 2 / 3, width, height),
    ])
    halves = band_weights([
        (0, 0, width / 2, height),
        (width / 2, 0, width, height),
    ])

    def report(weights: list[float], names: list[str], axis: str) -> None:
        top = max(weights)
        low = min(weights)
        if top < 0.45 or low > 0.12:
            return
        level = "warning"
        detail = " / ".join(f"{n} {v:.0%}" for n, v in zip(names, weights))
        out.append(issue(
            level, f"page.balance-{axis}", f"page {page}",
            f"{detail} of the page's mass — one band carries most of it "
            "while another is almost empty; move a figure, an object or a "
            "carrier so the eye can travel"))

    report(thirds, ["top", "middle", "bottom"], "vertical")
    report(halves, ["left", "right"], "horizontal")
    return out


def text_balance_issues(conti: dict, project: dict) -> list[dict]:
    """Where the carriers sit, by their own area. Two or more carriers only.

    A page whose every balloon is in the bottom band, or in one half, reads as
    a caption strip under the art no matter how the figures are arranged. This
    is the lettering half of the page balance: it judges only the text boxes,
    by area, so two small balloons and one large one count the same way.
    """
    out: list[dict] = []
    page = conti.get("page", "?")
    boxes = [[float(v) for v in t["bbox"]] for t in conti.get("texts", [])
             if isinstance(t.get("bbox"), list) and len(t["bbox"]) == 4]
    if len(boxes) < 2:
        return out
    width, height = 1.0, 1.0

    def area(b: list[float]) -> float:
        return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])

    total = sum(area(b) for b in boxes) or 1.0

    def weights(edges):
        out_w = []
        for (x1, y1, x2, y2) in edges:
            w = 0.0
            for b in boxes:
                ix = max(0.0, min(b[2], x2) - max(b[0], x1))
                iy = max(0.0, min(b[3], y2) - max(b[1], y1))
                w += ix * iy
            out_w.append(w / total)
        return out_w

    thirds = weights([(0, 0, width, height / 3),
                      (0, height / 3, width, height * 2 / 3),
                      (0, height * 2 / 3, width, height)])
    halves = weights([(0, 0, width / 2, height),
                      (width / 2, 0, width, height)])
    if max(thirds) >= 0.60 and min(thirds) <= 0.08:
        detail = " / ".join(f"{n} {v:.0%}" for n, v in
                            zip(["top", "middle", "bottom"], thirds))
        level = "error" if (max(thirds) >= 0.90 and len(boxes) >= 3) else "warning"
        out.append(issue(
            level, "text.page-balance", f"page {page}",
            f"{detail} of the carrier area — every balloon sits in one band; "
            "spread the lettering across the page (a caption above, a line in "
            "the middle, the reply below)"))
    if max(halves) >= 0.85:
        detail = " / ".join(f"{n} {v:.0%}" for n, v in
                            zip(["left", "right"], halves))
        out.append(issue(
            "warning", "text.page-balance-horizontal", f"page {page}",
            f"{detail} of the carrier area — the lettering hugs one side; "
            "move a carrier to the open half"))
    return out


def page_issues(contis: list[dict], project: dict, plan_type: dict[int, str]) -> list[dict]:
    """Dominant panel, page-type fit and focus on the dialogue cut."""
    issues: list[dict] = []
    pol = build.layout_policy(project)
    index_by_id = {row["id"]: row for row in build.layout_index()}
    for conti in contis:
        tpl = (conti.get("layout") or {}).get("template_id")
        where = f"page {conti.get('page', '?')}"
        if not tpl:
            continue          # layout.missing owns the report

        # Judge the boxes the renderer actually instantiates (weights and
        # focus_share applied), not the base template's nominal shape. A
        # resized focus is a real composition; the old base-only check called
        # it "all cuts equal" and contradicted the stage validator.
        for p in focus_shape_problems(
                tpl, conti.get("layout") or {},
                build.focus_cuts_of(conti), pol):
            issues.append(issue("error", "layout.wrong-shape", where, p))

        # the geometry and the one-per-episode rule are checked by
        # validate_episode (episode.near-duplicate-layout); this page pass
        # judges only what the page itself needs.
        mapping = build.assign_panels(conti, project)

        # geometric dominance and the focus rule are owned by
        # focus_shape_problems above: a page with no focus must stay even, and
        # a focus page must make its cuts largest. Orientation is only a
        # catalog label and no longer decides anything here.


    return issues
