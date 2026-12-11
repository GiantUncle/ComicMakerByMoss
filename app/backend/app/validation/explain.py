"""Turn a validation issue into why + evidence + an executable fix path.

The validators decide *that* a rule was broken. This module explains *what
value broke it* and *which MCP call repairs it*, using the same page data the
validators read. It is read-only: it never writes a page.

Every explanation has a status:

  fixed          a concrete tool path exists
  unsatisfiable  no data change satisfies the rule as written
  unmapped       the code has no catalogue entry yet (coverage gap)
  judged         a warning: report the standard, never invent content
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .. import units
from . import rules

REPO = Path(__file__).resolve().parents[3]


# ------------------------------------------------------------------ context
def _projects_root() -> Path:
    # the app's canonical project root (CM_PROJECTS or REPO/projects). Import
    # lazily so this module stays importable from the checker CLI.
    from .. import projects as _projects
    return Path(_projects.PROJECTS)


def _read(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def context(slug: str, ep: str, root: Path | None = None) -> dict:
    root = root or _projects_root() / slug
    project = _read(root / "project.json", {}) or {}
    pages: dict[int, dict] = {}
    pages_dir = root / "episodes" / ep / "pages"
    for path in sorted(pages_dir.glob("page-*.conti.json")):
        m = re.search(r"page-(\d+)\.conti\.json$", path.name)
        if not m:
            continue
        try:
            pages[int(m.group(1))] = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
    plan_rows: dict[int, dict] = {}
    assessment = _read(root / "episodes" / ep / "source" / "assessment.json", {}) or {}
    for row in assessment.get("page_breakdown") or []:
        try:
            plan_rows[int(row.get("page"))] = row
        except Exception:
            continue
    return {"root": root, "project": project, "pages": pages,
            "plan_rows": plan_rows, "slug": slug, "ep": ep}


# ------------------------------------------------------------------ helpers
def _panel_of(issue: dict) -> int | None:
    n = issue.get("panel")
    if isinstance(n, int):
        return n
    m = re.search(r"\bpanel\s+(\d+)", str(issue.get("where") or ""))
    return int(m.group(1)) if m else None


def _text_id(issue: dict) -> str | None:
    ref = issue.get("ref")
    if isinstance(ref, str) and ref:
        return ref
    where = str(issue.get("where") or "")
    if re.fullmatch(r"p\d+[-_][a-z0-9-]+", where):
        return where
    m = re.search(r"\b(p\d+-[a-z0-9-]+)\b", where)
    return m.group(1) if m else None


def _cut_boxes(conti: dict, project: dict) -> dict[int, list[float]]:
    from ..stages import build
    try:
        mapping = build.assign_panels(conti, project)
    except Exception:
        return {}
    out: dict[int, list[float]] = {}
    for n, panel in (mapping.get("assigned") or {}).items():
        box = panel.get("content_bbox") or panel.get("bbox")
        if isinstance(box, list) and len(box) == 4:
            out[int(n)] = [float(v) for v in box]
    return out


def _cut(conti: dict, n: int) -> dict:
    for p in conti.get("panels") or []:
        if int(p.get("n") or 0) == int(n):
            return p
    return {}


def _reading(conti: dict, project: dict) -> str:
    return str((conti.get("layout") or {}).get("reading")
               or project.get("reading_direction") or "rtl")


def _texts_in_cut(conti: dict, n: int) -> list[dict]:
    return [t for t in conti.get("texts") or []
            if t.get("panel_ref") == n]


def _first_text(conti: dict, n: int) -> dict | None:
    cut = _cut(conti, n)
    ids = [str(x) for x in (cut.get("dialogue") or [])]
    for tid in ids:
        for t in conti.get("texts") or []:
            if str(t.get("id")) == tid:
                return t
    texts = _texts_in_cut(conti, n)
    return texts[0] if texts else None


def _last_text(conti: dict, n: int) -> dict | None:
    cut = _cut(conti, n)
    ids = [str(x) for x in (cut.get("dialogue") or [])]
    for tid in reversed(ids):
        for t in conti.get("texts") or []:
            if str(t.get("id")) == tid:
                return t
    texts = _texts_in_cut(conti, n)
    return texts[-1] if texts else None


def _box(t: dict | None) -> list[float] | None:
    b = (t or {}).get("bbox")
    if isinstance(b, list) and len(b) == 4:
        return [float(v) for v in b]
    return None


def _center(box: list[float]) -> tuple[float, float]:
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def _head_boxes(cut: dict, box: list[float], reading: str) -> list[dict]:
    from ..stages import compose
    try:
        slots = compose.figure_slots(cut, box, reading)
    except Exception:
        return []
    out = []
    for s in slots:
        try:
            out.append({"id": s.get("id"), "box": compose.head_box(s),
                        "head_d": float(s["w"]) * compose.HEAD_OF_BODY})
        except Exception:
            continue
    return out


def _overlap(a: list[float], b: list[float]) -> float:
    x = min(a[2], b[2]) - max(a[0], b[0])
    y = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, x) * max(0.0, y)


def _area(b: list[float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


# ------------------------------------------------------------------ evidence
def _evidence(code: str, issue: dict, ctx: dict) -> dict:
    page = issue.get("page")
    conti = (ctx.get("pages") or {}).get(int(page)) if page else None
    if not conti:
        return {}
    project = ctx.get("project") or {}
    n = _panel_of(issue)
    if n is None:
        tid0 = _text_id(issue)
        if tid0:
            for t in conti.get("texts") or []:
                if str(t.get("id")) == tid0:
                    n = t.get("panel_ref")
                    break
    boxes = _cut_boxes(conti, project)
    reading = _reading(conti, project)
    rtl = reading != "ltr"
    cut = _cut(conti, n) if n else {}
    box = boxes.get(n) if n else None
    ev: dict[str, Any] = {"reading": reading}
    if n:
        ev["panel"] = int(n)

    def text_ev(t: dict | None) -> dict:
        b = _box(t)
        if not b:
            return {}
        cx, cy = _center(b)
        return {"text": str((t or {}).get("id") or ""), "bbox": b,
                "center_x": round(cx, 6), "center_y": round(cy, 6)}

    if code in ("flow.cut-start-side", "flow.cut-end-side"):
        t = _first_text(conti, n) if code.endswith("start-side") \
            else _last_text(conti, n)
        ev.update(text_ev(t))
        if box:
            ev["cut_center_x"] = round((box[0] + box[2]) / 2, 1)
            ev["cut_bbox"] = box
            ev["required"] = "center_x >= cut_center_x" if rtl \
                else "center_x <= cut_center_x"
        return ev

    if code == "flow.reversed":
        t = None
        tid = _text_id(issue)
        if tid:
            t = next((x for x in conti.get("texts") or []
                      if str(x.get("id")) == tid), None)
        ev.update(text_ev(t))
        if box:
            ev["cut_bbox"] = box
            ev["required"] = "move left (RTL), never right"
        return ev

    if code == "flow.up":
        t = None
        tid = _text_id(issue)
        if tid:
            t = next((x for x in conti.get("texts") or []
                      if str(x.get("id")) == tid), None)
        ev.update(text_ev(t))
        ev["required"] = "each node lower than the one before"
        return ev

    if code == "flow.cut-transition":
        m = re.search(r"cut\s+(\d+)->(\d+)", str(issue.get("where") or ""))
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            ta, tb = _last_text(conti, a), _first_text(conti, b)
            ev.update({"from": text_ev(ta), "to": text_ev(tb),
                       "required": "to.center_x > from.center_x" if rtl
                       else "to.center_x < from.center_x"})
        return ev

    if code in ("text.covers-figure", "text.covers-figure-body",
                "text.covers-object", "text.off-object-axis",
                "text.centred-balloon", "text.blocks-looking-room",
                "text.bad-aspect", "text.outside-own-cut"):
        tid = _text_id(issue)
        t = next((x for x in conti.get("texts") or []
                  if str(x.get("id")) == tid), None)
        ev.update(text_ev(t))
        if box:
            ev["cut_bbox"] = box
        if t and box:
            a = units.aspect(box)
            ev["aspect"] = round(a if a >= 1 else (1 / a if a else 0), 2)
        if code in ("text.covers-figure", "text.blocks-looking-room"):
            if box:
                heads = _head_boxes(cut, box, reading)
                for h in heads:
                    hit = _overlap(box, h["box"])
                    if hit > 0:
                        ev.setdefault("faces", []).append(
                            {"id": h["id"], "head_box": h["box"],
                             "overlap_ratio": round(hit, 6)})
        if code == "text.centred-balloon" and box:
            ev["cut_center_x"] = round((box[0] + box[2]) / 2, 1)
        if code == "text.bad-aspect":
            ev["max_aspect"] = 2.5
        return ev

    if code in ("page.head-scale-flat", "page.head-scale-spread"):
        page_w = max([float(b[2]) for b in boxes.values()] + [1.0])
        heads: list[dict] = []
        for pn, pb in boxes.items():
            ch = max(1e-6, float(pb[3]) - float(pb[1]))
            for h in _head_boxes(_cut(conti, pn), pb, reading):
                hb = h["box"]
                hh = max(0.0, hb[3] - hb[1])
                head_d = float(h.get("head_d") or 0.0)
                frac = (head_d / units.PAGE_ASPECT) / ch if head_d else 0.0
                cls = "L" if frac >= 0.45 else "M" if frac >= 0.22 else "S"
                cx = (hb[0] + hb[2]) / 2
                third = 0 if cx < page_w / 3 else \
                    1 if cx < page_w * 2 / 3 else 2
                heads.append({
                    "id": h["id"], "panel": pn, "head_box": hb,
                    "head_height": round(hh, 6),
                    "head_diameter": round(head_d, 6),
                    "cut_height": round(ch, 6),
                    "frac": round(frac, 3), "class": cls,
                    "third": ("left", "centre", "right")[third],
                })
        ev["heads"] = heads
        ev["bands"] = {"L": ">=45%", "M": ">=22%", "S": "<22%"}
        ev["thirds"] = {"left": "x < W/3",
                        "centre": "W/3 .. 2W/3", "right": "x > 2W/3"}
        ev["required"] = ("at least two classes L/M/S"
                          if code.endswith("flat")
                          else "L/M heads in different thirds")
        return ev

    if code == "page.clustered-carriers":
        page_w = max([float(b[2]) for b in boxes.values()] + [1.0])
        carriers = []
        for t in conti.get("texts") or []:
            b = _box(t)
            if b is None or str(t.get("kind")) == "sfx":
                continue
            carriers.append({"id": str(t.get("id")), "bbox": b,
                             "center_x": round((b[0] + b[2]) / 2, 1)})
        ev["carriers"] = carriers
        if carriers:
            xs = [c["center_x"] for c in carriers]
            ev["spread"] = round(max(xs) - min(xs), 6)
            ev["required"] = 0.30
        return ev

    if code == "layout.focus-not-largest":
        tpl = str((conti.get("layout") or {}).get("template_id") or "")
        ev["template_id"] = tpl
        ev["page_type"] = conti.get("page_type")
        ev["focus_cuts"] = conti.get("focus_cuts")
        areas = {int(k): round(_area(v), 6) for k, v in boxes.items()}
        ev["panel_areas"] = areas
        if areas:
            ev["biggest"] = max(areas, key=areas.get)
        talk: dict[int, int] = {}
        for t in conti.get("texts") or []:
            if str(t.get("kind") or "") not in ("dialogue", "thought", "shout"):
                continue
            src = t.get("source") or {}
            body = src.get("ko") or next(iter(src.values()), "") \
                if isinstance(src, dict) else ""
            if not body:
                body = "".join((t.get("lines") or {}).get("ko") or [])
            nref = t.get("panel_ref")
            if isinstance(nref, int) and nref in areas:
                talk[nref] = talk.get(nref, 0) + len(str(body))
        if talk:
            focus_n = max(talk, key=talk.get)
            ev["dialogue_length_by_cut"] = talk
            ev["focus_n"] = focus_n
            ev["focus_area"] = areas.get(focus_n)
            ev["biggest_area"] = areas.get(ev["biggest"])
        return ev

    if code.startswith("layout."):
        tpl = str((conti.get("layout") or {}).get("template_id") or "")
        ev["template_id"] = tpl
        ev["page_type"] = conti.get("page_type")
        ev["focus_cuts"] = conti.get("focus_cuts")
        areas = {int(k): round(_area(v), 6) for k, v in boxes.items()}
        ev["panel_areas"] = areas
        if areas:
            ev["biggest"] = max(areas, key=areas.get)
        focus = [int(x) for x in (conti.get("focus_cuts") or [])
                 if str(x).isdigit()]
        ev["focus_areas"] = {f: areas.get(f) for f in focus}
        return ev

    if code == "comp.repeated-rhythm":
        m = re.search(r"cut\s+(\d+)->(\d+)", str(issue.get("where") or ""))
        if m:
            cuts = [int(m.group(1)), int(m.group(2))]
            ev["cuts"] = cuts
            ev["cut_boxes"] = {str(k): boxes.get(k) for k in cuts}
            ev["texts_in_cut"] = {
                str(k): [{"id": t.get("id"), "bbox": t.get("bbox")}
                         for t in conti.get("texts") or []
                         if t.get("panel_ref") == k]
                for k in cuts
            }
            heads = {}
            for k in cuts:
                bk = boxes.get(k)
                heads[str(k)] = ([{"id": h.get("id"), "head_box": h.get("box")}
                                  for h in _head_boxes(_cut(conti, k), bk,
                                                       reading)]
                                 if bk else [])
            ev["figure_heads"] = heads
        return ev

    if code in ("text.page-balance", "text.page-balance-horizontal",
                "page.balance-vertical", "page.balance-horizontal"):
        bands = {"top": 0, "middle": 0, "bottom": 0}
        xs = {"left": 0, "right": 0}
        for t in conti.get("texts") or []:
            b = _box(t)
            if not b:
                continue
            cy = (b[1] + b[3]) / 2
            key = "top" if cy < 1 / 3 else \
                "middle" if cy < 2 / 3 else "bottom"
            bands[key] += 1
            xs["left" if (b[0] + b[2]) / 2 < 0.5 else "right"] += 1
        ev["bands"] = bands
        ev["sides"] = xs
        return ev

    return ev


# ------------------------------------------------------------------ compose
def _why(issue: dict, rule: dict, ev: dict) -> str:
    code = str(issue.get("code") or "")
    if code == "flow.cut-start-side" and "center_x" in ev:
        need = ev.get("required", "reading side")
        return (f"첫 캐리어 {ev.get('text')} 중심 x={ev.get('center_x')}, "
                f"컷 중심 x={ev.get('cut_center_x')} → 요구: {need}")
    if code == "flow.reversed" and "center_x" in ev:
        return (f"{ev.get('text')} 중심 x={ev.get('center_x')}가 읽기선을 "
                f"되돌린다 (RTL은 오른쪽→왼쪽)")
    if code == "flow.up" and "center_y" in ev:
        return f"{ev.get('text')} 중심 y={ev.get('center_y')}가 이전 노드보다 위"
    if code == "flow.cut-transition" and ev.get("from"):
        return (f"이전 행 마지막 x={ev['from'].get('center_x')} → "
                f"다음 행 첫 x={ev['to'].get('center_x')}")
    if code == "layout.focus-not-largest" and ev.get("panel_areas"):
        return (f"가장 대화가 많은 컷={ev.get('focus_n')} "
                f"면적={ev.get('focus_area')}, 가장 큰 패널="
                f"{ev.get('biggest')} 면적={ev.get('biggest_area')}")
    if code == "layout.big-panel-without-focus" and ev.get("template_id"):
        return (f"{ev.get('template_id')}는 큰 상/하 패널을 쓰지만 "
                f"page_type={ev.get('page_type')}이고 focus={ev.get('focus_cuts')}")
    if code == "layout.big-side-without-character" and ev.get("template_id"):
        return (f"{ev.get('template_id')}는 큰 측면 패널을 쓰지만 "
                f"page_type={ev.get('page_type')}는 인물 페이지가 아니다")
    if code == "text.covers-figure" and ev.get("faces"):
        f = ev["faces"][0]
        return (f"{ev.get('text')} 상자가 {f['id']} 얼굴과 "
                f"{f.get('overlap_ratio')} (페이지 비율) 겹친다")
    if code == "text.centred-balloon" and "center_x" in ev:
        return (f"{ev.get('text')} 중심 x={ev.get('center_x')}가 컷 중심 "
                f"x={ev.get('cut_center_x')}와 일치한다")
    if code == "text.bad-aspect" and "aspect" in ev:
        return f"{ev.get('text')} 비율 {ev.get('aspect')}:1 (최대 2.5:1)"
    if code in ("text.page-balance", "text.page-balance-horizontal") \
            and ev.get("bands"):
        return f"캐리어 밴드 분포 {ev.get('bands')}, 좌우 {ev.get('sides')}"
    if code == "comp.repeated-rhythm":
        return f"연속 컷 {ev.get('cuts')}의 side/row 시그니처가 같다"
    if code.startswith("lettering."):
        return rule.get("judge") or issue.get("message") or rule.get("title", "")
    return issue.get("message") or rule.get("title", "")


def _fix(rule: dict, issue: dict, ev: dict, slug: str, ep: str) -> list[dict]:
    out = []
    page = issue.get("page")
    panel = _panel_of(issue) or ev.get("panel")
    text_id = _text_id(issue)
    for step in rule.get("fix") or []:
        args = dict(step.get("args") or {})
        args.setdefault("slug", slug)
        args.setdefault("ep", ep)
        if page:
            args.setdefault("page", int(page))
        if step.get("tool") == "stages_retake":
            args.setdefault("pages", [int(page)] if page else None)
            args.setdefault("feedback", issue.get("message"))
        if step.get("tool") == "stages_retemplate" and page:
            args.setdefault("page", int(page))
        if step.get("focus_from_evidence") and ev.get("focus_n"):
            args["focus_panels"] = str(int(ev["focus_n"]))
        item = {
            "tool": step.get("tool"),
            "when": step.get("when"),
            "args": {k: v for k, v in args.items() if v is not None},
        }
        if step.get("edit"):
            edit = str(step["edit"])
            if text_id:
                edit = edit.replace("[id]", f"[{text_id}]")
            edit = edit.replace("[first_carrier]",
                                f"[{ev.get('text') or 'first_carrier'}]")
            edit = edit.replace("[last_carrier]",
                                f"[{ev.get('text') or 'last_carrier'}]")
            if panel:
                edit = edit.replace("[n]", str(panel))
                edit = edit.replace("[panel]", str(panel))
            item["edit"] = edit
            if step.get("tool") == "pages_put" and page:
                item["prepare"] = {
                    "tool": "pages_get",
                    "args": {"slug": slug, "ep": ep, "page": int(page),
                             "kind": "conti"},
                }
                item["apply"] = (
                    f"edit the returned conti at {edit}, then call pages_put "
                    "with kind='conti' and content=<the edited conti JSON>")
        if text_id:
            item["text"] = text_id
        if panel:
            item["panel"] = panel
        if ev.get("suggested_bbox"):
            item["suggested_bbox"] = ev["suggested_bbox"]
        out.append(item)
    return out


def explain_issue(issue: dict, ctx: dict) -> dict:
    code = str(issue.get("code") or "")
    rule = rules.rule_for(code)
    ev = _evidence(code, issue, ctx)
    ev.update(issue.get("data") or {})
    fixes = _fix(rule, issue, ev, ctx.get("slug", ""), ctx.get("ep", ""))
    level = str(issue.get("level") or rule.get("default_level") or "error")
    if level != "error":
        status = "judged"
    elif rule.get("status") == "unmapped":
        status = "unmapped"
    elif fixes:
        status = "fixed"
    else:
        status = "unsatisfiable"
    return {
        "key": f"{code}@{issue.get('where')}",
        "issue": {k: issue.get(k) for k in
                  ("level", "code", "domain", "page", "where", "message")},
        "rule": {
            "code": code,
            "title": rule.get("title"),
            "invariant": rule.get("invariant"),
        },
        "status": status,
        "why": _why(issue, rule, ev),
        "evidence": ev,
        "fix": fixes,
        "rerun": rule.get("rerun"),
        "then": [{"tool": "verify_run", "args": {"slug": ctx.get("slug"),
                                                 "ep": ctx.get("ep")}}]
        if level == "error" else [],
        "judge": rule.get("judge"),
    }


def explain_issues(slug: str, ep: str, issues: list[dict],
                   root: Path | None = None) -> dict:
    ctx = context(slug, ep, root)
    explained = [explain_issue(i, ctx) for i in issues]
    groups: dict[str, dict] = {}
    for e in explained:
        code = e["issue"].get("code")
        g = groups.setdefault(code, {"code": code, "n": 0, "pages": [],
                                     "status": e["status"],
                                     "title": e.get("rule", {}).get("title")})
        g["n"] += 1
        p = e["issue"].get("page")
        if p is not None and p not in g["pages"]:
            g["pages"].append(p)
    errors = [e for e in explained if e["issue"].get("level") == "error"]
    nxt = next((e for e in errors if e["status"] == "fixed"), None) or \
        next((e for e in errors), None)
    return {
        "slug": slug, "ep": ep,
        "counts": {"errors": len(errors),
                   "warnings": len(explained) - len(errors)},
        "groups": sorted(groups.values(), key=lambda g: (-g["n"], g["code"] or "")),
        "explained": explained,
        "next": None if nxt is None else {
            "key": nxt["key"], "status": nxt["status"],
            "why": nxt["why"], "fix": nxt["fix"][:1],
        },
        "missing_rules": rules.missing([str(i.get("code")) for i in issues]),
    }


WORKFLOW = """\
0. 세션 시작: mcp_guide의 session_protocol + fixing_errors를 먼저 읽는다. 프로젝트 작업(읽기·탐색·시뮬레이션·쓰기)은 전부 MCP 도구로만 한다. 임시 스크립트/직접 파일 편집으로 탐색하지 마라. 주장은 범위(등록 오류 vs 시각 품질)를 명시하고, 수치는 이번 세션 verify_run에서만 인용한다.
1. verify_run {slug, ep} - 그룹과 next를 읽는다.
2. issues_explain {slug, ep, codes?, pages?} - 각 오류의 why/evidence/fix.
3. fix.options를 순서대로 실행한다 (tool + args + edit).
   - pages_put은 conti 전체를 쓰는 도구다. edit에 적힌 필드만 바꾼다.
   - 캐리어 bbox를 옮기기 전에 pages_place_candidates로 규칙을 통과하는 후보를 받아라. 시작쪽 오류면 best_start_ok를, 그 외에는 점수 상위 후보를 pages_try_move로 시뮬레이션해 오류가 줄고 새 오류가 없는 것만 pages_put으로 적용하라. 후보가 없거나 점수가 음수이면 억지로 옮기지 마라.
   - 균형/밀도 판단 전에는 pages_density로 그림·글자 채널을 따로 확인해라. 한 채널만 몰린 페이지에 다른 채널을 옮기는 것은 답이 아니다.
   - 글자 이동만으로 안 풀리면 결합 변수를 넓혀라: 인물 슬롯/크기/시선, beats 순서, 문장 끝 분리(chain)·재줄바꿈, 내레이션 배치, 레이아웃 weights/focus_share, 컷 순서. 이웃을 얼려둔 채 두 규칙을 상충이라고 부르지 마라.
   - layout은 pages_relayout → stages_retemplate → pages_reorder_cut 순서.
4. 위 공간을 탐색한 뒤에도 풀리지 않을 때만 status가 unsatisfiable/conflict라고 보고하고, 탐색한 변수와 상충하는 규칙을 명시해 사람에게 선택지를 보고한다. 못 풀리면 우선 탐색/도구 부족을 의심한다.
5. 수정한 페이지의 스테이지를 다시 돌린 뒤 verify_run으로 재검증한다.
   - 오류를 없애기 위해 검사기/임계값/카탈로그를 바꾸지 않는다.
   - 경고는 판단 기준이며, 대사를 지어내 경고를 없애지 않는다.
"""


def rules_index() -> dict:
    return {"codes": rules.codes(), "count": len(rules.codes()),
            "workflow": WORKFLOW}
