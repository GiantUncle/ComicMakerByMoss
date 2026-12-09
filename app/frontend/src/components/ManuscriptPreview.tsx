import { useMemo } from "react";
import type { Figure, PreviewModel, PreviewShape } from "../api";
import { isVertical } from "../lib/lettering";
import ComicalBalloons from "./ComicalBalloons";

type SceneMarker = {
  x: number;
  y: number;
  w: number;
  h: number;
  lx: number;
  ly: number;
  label: string;
  shape: "bg" | "object";
};

/**
 * Where the reader must see the background or an object.
 *
 * A wide/establishing cut carries the background; an insert or a cut whose
 * reference list names a prop carries the object. The marker sits where that
 * thing will be drawn - the background in the upper band away from the
 * anchor figure, the object on the side the character looks toward (or the
 * centre of an insert) - never in a corner of a character-only cut.
 */
function sceneMarkers(
  s: PreviewShape,
  texts: PreviewShape[] = [],
  pageWidth = 992,
): SceneMarker[] {
  if (s.kind !== "panel") return [];
  const out: SceneMarker[] = [];
  const cx = s.x + s.w / 2;
  const cy = s.y + s.h / 2;
  const figs = s.figures ?? [];
  // an object is the subject only when the conti says so explicitly, or when
  // the cut is an insert with no character in it. A character cut that merely
  // mentions a prop in ref_ids is still a character cut.
  const wantsObject =
    (s.object_at === "center" ||
      s.object_at === "top" ||
      s.object_at === "bottom" ||
      s.object_at === "left" ||
      s.object_at === "right" ||
      (s.tag === "OBJ" && figs.length === 0)) &&
    s.object_at !== "outside";
  // a background is the subject only when no character carries the cut: a
  // two-person dialogue in a train car is a character scene, not a background
  // plate. (The conti's wide shot does not make the backdrop the subject.)
  const wantsBg = !!s.bg && figs.length === 0 && s.shot !== "insert";
  // what already occupies the cut: a background label must sit in the open
  // picture area, never in the corner or on a face
  const taken = [
    ...figs.map((f) => ({ x: f.x, y: f.y, w: f.w, h: f.h })),
    ...texts
      .filter((t) => t.kind === "text")
      .filter((t) =>
        Math.min(t.x + t.w, s.x + s.w) - Math.max(t.x, s.x) > 0 &&
        Math.min(t.y + t.h, s.y + s.h) - Math.max(t.y, s.y) > 0,
      )
      .map((t) => ({ x: t.x, y: t.y, w: t.w, h: t.h })),
  ];
  const clear = (x: number, y: number, w: number, h: number) =>
    taken.reduce((sum, q) => {
      const ox = Math.max(0, Math.min(x + w, q.x + q.w) - Math.max(x, q.x));
      const oy = Math.max(0, Math.min(y + h, q.y + q.h) - Math.max(y, q.y));
      return sum + ox * oy;
    }, 0);
  const W = 84;
  const H = 30;
  const place = (preferX: number, preferY: number) => {
    const xs = [
      preferX,
      s.x + s.w * 0.5,
      s.x + s.w * 0.25,
      s.x + s.w * 0.75,
      s.x + s.w * 0.15,
      s.x + s.w * 0.85,
    ];
    const ys = [
      preferY,
      s.y + s.h * 0.16,
      s.y + s.h * 0.32,
      s.y + s.h * 0.5,
      s.y + s.h * 0.18,
      s.y + s.h * 0.68,
    ];
    let best = { x: s.x + 12, y: s.y + 12, score: Infinity };
    for (const px of xs) {
      for (const py of ys) {
        const x = Math.max(s.x + 8, Math.min(px - W / 2, s.x + s.w - W - 8));
        const y = Math.max(s.y + 8, Math.min(py - H / 2, s.y + s.h - H - 8));
        // distance from the top edge is a mild preference: a backdrop reads
        // above the figures
        const score = clear(x, y, W, H) * 10 + (y - s.y) / s.h;
        if (score < best.score) best = { x, y, score };
      }
    }
    return { x: best.x, y: best.y };
  };
  if (wantsBg) {
    const p = place(cx, s.y + s.h * 0.16);
    out.push({
      x: s.x + 10,
      y: s.y + 10,
      w: s.w - 20,
      h: s.h - 20,
      lx: p.x,
      ly: p.y,
      label: "배경",
      shape: "bg",
    });
  }
  if (wantsObject) {
    // an object cut puts its subject in the centre of the cut. The lettering
    // moves aside (left/right); the object never slides up or down to make room.
    // One marker ratio on every cut. Its size follows the page width, never
    // the cut: the diamond is not squeezed or stretched to fit the panel.
    const ow = pageWidth * 0.16;
    const oh = ow;
    out.push({
      x: cx - ow / 2,
      y: cy - oh / 2,
      w: ow,
      h: oh,
      lx: cx - 34,
      ly: cy - 11,
      label: "물건",
      shape: "object",
    });
  }
  return out;
}


/**
 * Draws a compiled prompt as a manuscript page.
 *
 * The reference pages this app has to produce are the reason for the shapes
 * here: a panel is a ruled box that can bleed or sit alone; a 말풍선 is a round
 * balloon with a tail that points at the speaker; a 세로 내레이션 box is a tall
 * rectangle its words run down; a 효과음 is lettering with no box at all, bold
 * enough to sit on the art; a 이름표 is a small tag by the speaker. Everything
 * comes from the prompt, so the page can be judged before anything is drawn.
 */

interface Props {
  model: PreviewModel;
  showBorders?: boolean;
  showLettering?: boolean;
  showCaptions?: boolean;
  showGrid?: boolean;
  /** the measurement lattice: a hex grid whose shading is how much of a cell
      the page's ink covers. A view aid only - it never feeds a validator. */
  showHex?: boolean;
  showFigures?: boolean;
  /** number every element in reading order and tie the numbers with a line */
  showOrder?: boolean;
  /** conti text ids the validator reports on this page: drawn in red */
  badRefs?: string[];
  /** cut numbers the validator reports on this page: drawn in red */
  badCuts?: number[];
  selected?: number | null;
  onSelect?: (shape: PreviewShape) => void;
  /** rtl or ltr; shown on the page so the reading order is never implicit */
  reading?: string;
  /** the tallest the page may draw (default 72vh; editors pass "none") */
  maxHeight?: string;
}

export default function ManuscriptPreview({
  model,
  showBorders = true,
  showLettering = true,
  showCaptions = true,
  showGrid = false,
  showHex = false,
  showFigures = true,
  showOrder = false,
  badRefs = [],
  badCuts = [],
  selected = null,
  onSelect,
  reading,
  maxHeight = "72vh",
}: Props) {
  const { width, height, shapes } = model;
  const dir = reading ?? model.reading;
  // the page's reading origin (top-right for RTL, top-left for LTR): the
  // empty ring the path starts from. Declared here so the renderer sees it.
  let start: { x: number; y: number } | null = null;
  const step = Math.round(width / 10);
  // the authored lettering size: the same number the composition pass used to
  // decide the boxes. Nothing is shrunk to fit after the fact.
  const bodyFont = Math.max(14, Math.min(40, height / 68));

  // The measurement lattice. A pointy-top hex grid spans the page; each cell's
  // fill is the share of it the page's ink covers (figures and text boxes),
  // sampled at seven points. The lattice is derived from the page width, so the
  // same page shows the same cells at S, M, L and XL - the numbers are ratios,
  // never pixels. It is a reading aid: validators keep using exact geometry.
  const hex = useMemo(() => {
    if (!showHex) return null;
    const cols = Math.max(12, Math.round(width / 56));
    const r = width / (cols * Math.sqrt(3)); // circumradius
    const hstep = Math.sqrt(3) * r; // centre-to-centre, same row
    const vstep = 1.5 * r; // centre-to-centre, next row
    const rows = Math.ceil(height / vstep) + 1;
    const inks: { x: number; y: number; w: number; h: number }[] = [];
    for (const s of shapes) {
      if (s.kind === "text") inks.push(s);
      else for (const f of s.figures ?? []) inks.push(f);
    }
    const inked = (px: number, py: number) =>
      inks.some((q) => px >= q.x && px <= q.x + q.w && py >= q.y && py <= q.y + q.h);
    const cells: { d: string; cov: number }[] = [];
    for (let row = 0; row < rows; row++) {
      const cy = row * vstep + r;
      if (cy - r > height) break;
      for (let col = 0; col <= cols; col++) {
        const cx = hstep * (col + 0.5 * (row % 2));
        if (cx - hstep / 2 > width) break;
        let hits = 0;
        for (let k = 0; k < 7; k++) {
          const a = Math.PI / 6 + k * (Math.PI / 3);
          const px = k === 0 ? cx : cx + Math.cos(a) * r * 0.62;
          const py = k === 0 ? cy : cy + Math.sin(a) * r * 0.62;
          if (inked(px, py)) hits++;
        }
        let d = "";
        for (let k = 0; k < 6; k++) {
          const a = Math.PI / 6 + k * (Math.PI / 3);
          d += `${k ? "L" : "M"}${(cx + Math.cos(a) * r).toFixed(1)} ` +
            `${(cy + Math.sin(a) * r).toFixed(1)} `;
        }
        cells.push({ d: `${d}Z`, cov: hits / 7 });
      }
    }
    // The same lattice in words: how many cells a text box covers, and how
    // many cells separate the closest pair of text boxes (edge to edge).
    const texts = shapes.filter((s) => s.kind === "text");
    const cellArea = (3 * Math.sqrt(3) / 2) * r * r;
    const sizes = texts.map((t) => (t.w * t.h) / cellArea);
    let nearest = Infinity;
    for (let i = 0; i < texts.length; i++) {
      for (let j = i + 1; j < texts.length; j++) {
        const a = texts[i];
        const b = texts[j];
        const dx = Math.max(0, Math.max(a.x - (b.x + b.w), b.x - (a.x + a.w)));
        const dy = Math.max(0, Math.max(a.y - (b.y + b.h), b.y - (a.y + a.h)));
        nearest = Math.min(nearest, Math.hypot(dx, dy) / hstep);
      }
    }
    return {
      cols,
      cells,
      minSize: sizes.length ? Math.min(...sizes) : 0,
      maxSize: sizes.length ? Math.max(...sizes) : 0,
      nearest: Number.isFinite(nearest) ? nearest : null,
    };
  }, [showHex, width, height, shapes]);

  // reading order: the cuts in the order the page is read - the right column
  // first for rtl, the left first for ltr - and inside each cut its elements
  // (a figure's head, an object placeholder, the lettering) ordered by
  // position. The chain follows the conti's cuts, not a page-wide sort.
  const order: { x: number; y: number; label: string; panel?: number }[] = [];
  if (showOrder) {
    const ov = (
      a: { x: number; y: number; w: number; h: number },
      b: { x: number; y: number; w: number; h: number },
    ) =>
      Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) *
      Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
    const panels = shapes.filter((s) => s.kind === "panel");
    // where the page begins: RTL starts at the top-right corner of the
    // topmost right cut, LTR at the top-left corner of the topmost left cut.
    // That origin is an empty ring (no number); the numbered chain starts after it.
    const topY = panels.length ? Math.min(...panels.map((p) => p.y)) : 0;
    const tops = panels.filter((p) => Math.abs(p.y - topY) < 2);
    const originPanel = tops.length
      ? tops.reduce((a, b) =>
          dir === "ltr"
            ? a.x < b.x ? a : b
            : a.x + a.w > b.x + b.w ? a : b,
        )
      : null;
    start = originPanel
      ? dir === "ltr"
        ? { x: originPanel.x, y: originPanel.y }
        : { x: originPanel.x + originPanel.w, y: originPanel.y }
      : null;
    const texts = shapes.filter((s) => s.kind === "text");
    const owner = new Map<number, number>();
    for (const t of texts) {
      let bestN = 0;
      let bestOv = 0;
      for (const p of panels) {
        const o = ov(t, p);
        if (o > bestOv) {
          bestOv = o;
          bestN = p.n ?? 0;
        }
      }
      owner.set(t.id, bestN);
    }
    const label = (t: PreviewShape) =>
      t.style === "plain" ? "효과음" : t.style === "rect" ? "내레이션" : "말풍선";
    // columns: panels sharing a horizontal band; read right to left for rtl
    const cols: { x1: number; x2: number; ps: PreviewShape[] }[] = [];
    for (const p of panels) {
      const col = cols.find((c) => Math.min(c.x2, p.x + p.w) - Math.max(c.x1, p.x) > 0);
      if (col) {
        col.ps.push(p);
        col.x1 = Math.min(col.x1, p.x);
        col.x2 = Math.max(col.x2, p.x + p.w);
      } else {
        cols.push({ x1: p.x, x2: p.x + p.w, ps: [p] });
      }
    }
    for (let merging = true; merging; ) {
      merging = false;
      outer: for (let i = 0; i < cols.length; i++) {
        for (let j = i + 1; j < cols.length; j++) {
          if (Math.min(cols[i].x2, cols[j].x2) - Math.max(cols[i].x1, cols[j].x1) > 0) {
            cols[i].ps.push(...cols[j].ps);
            cols[i].x1 = Math.min(cols[i].x1, cols[j].x1);
            cols[i].x2 = Math.max(cols[i].x2, cols[j].x2);
            cols.splice(j, 1);
            merging = true;
            break outer;
          }
        }
      }
    }
    // the conti's own order of cuts: cut 1 first, wherever it sits on the page
    for (const p of cols.flatMap((c) => c.ps).sort((a, b) => (a.n ?? 0) - (b.n ?? 0))) {
      const heads = p.figures ?? [];
      const mine = texts.filter((t) => owner.get(t.id) === p.n);
      // the markers for the background/object the reader must see come first
      // in the cut, at the place each will actually be drawn
      const items: { x: number; y: number; label: string; panel?: number }[] =
        sceneMarkers(p, mine, width).map((m) => ({ x: m.lx + 34, y: m.ly + 11, label: m.label, panel: p.n }));
      const usedH = new Set<string>();
      const usedT = new Set<number>();
      // the cut's own order, when the conti declares one: a figure id, or
      // "text" for the next lettering item - so a description of the character
      // before the line puts the figure first, a line before it the balloon
      for (const b of p.beats ?? []) {
        if (b === "text") {
          const t = mine.find((x) => !usedT.has(x.id));
          if (!t) continue;
          usedT.add(t.id);
          items.push({ x: t.x + t.w / 2, y: t.y + t.h / 2, label: label(t), panel: p.n });
        } else {
          const f = heads.find((h) => h.id === b && !usedH.has(h.id));
          if (!f) continue;
          usedH.add(f.id);
          items.push({ x: f.x + f.w / 2, y: f.y + f.w * 0.17, label: "인물", panel: p.n });
        }
      }
      // the CONTI is the plan, not the drawn position: read the figures in the
      // panel's character order and the lines in its dialogue order. If the
      // placed boxes contradict that plan, the checker reports it - the
      // overlay never re-sorts the story to match the layout.
      // a spoken line reads speaker -> balloon -> listener. The speaker is the
      // conti's `speaker`; when it maps to a figure, that face leads, then the
      // line, then the rest in the conti's own order.
      const headById = new Map(heads.map((h) => [h.id, h]));
      for (const t of mine) {
        if (!t.speaker || usedT.has(t.id)) continue;
        const f = headById.get(t.speaker);
        if (!f) continue;
        if (!usedH.has(f.id)) {
          usedH.add(f.id);
          items.push({ x: f.x + f.w / 2, y: f.y + f.w * 0.17, label: "인물", panel: p.n });
        }
        usedT.add(t.id);
        items.push({ x: t.x + t.w / 2, y: t.y + t.h / 2, label: label(t), panel: p.n });
      }
      const charRank = new Map((p.characters ?? []).map((id, i) => [id, i]));
      const dlgRank = new Map((p.dialogue ?? []).map((id, i) => [id, i]));
      const rest = [
        ...heads
          .filter((f) => !usedH.has(f.id))
          .sort((a, b) => (charRank.get(a.id) ?? 99) - (charRank.get(b.id) ?? 99))
          .map((f) => ({ x: f.x + f.w / 2, y: f.y + f.w * 0.17, label: "인물", panel: p.n })),
        ...mine
          .filter((t) => !usedT.has(t.id))
          .sort((a, b) => (dlgRank.get(a.ref ?? "") ?? 99) - (dlgRank.get(b.ref ?? "") ?? 99))
          .map((t) => ({ x: t.x + t.w / 2, y: t.y + t.h / 2, label: label(t), panel: p.n })),
      ];
      items.push(...rest);
      if (!items.length) {
        // nothing in this cut to point at: mark the cut itself, so the chain
        // still passes through it in order
        items.push({
          x: p.x + p.w / 2,
          y: p.y + p.h / 2,
          label: p.tag === "OBJ" ? "오브젝트" : "컷",
          panel: p.n,
        });
      }
      order.push(...items);
    }
    for (const t of texts) {
      if ((owner.get(t.id) ?? 1) > 0) continue;
      order.push({ x: t.x + t.w / 2, y: t.y + t.h / 2, label: label(t) });
    }
  }

  return (
    <div style={{ position: "relative", width: "100%", lineHeight: 0 }}>
      <svg
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="xMidYMid meet"
      style={{
        display: "block",
        width: "100%",
        height: "auto",
        maxHeight,
        aspectRatio: `${width} / ${height}`,
        // a page is a sheet of paper: white, edged, lying on the workspace
        background: "var(--surface)",
        border: "1px solid var(--panel-preview-line)",
        borderRadius: 2,
        boxShadow: "0 1px 2px rgba(0,0,0,.18), 0 12px 32px rgba(0,0,0,.12)",
      }}
      role="img"
      aria-label={`원고 — ${width} × ${height} px, 컷 ${model.panel_count}, 글자 ${model.text_count}`}
    >
      {showGrid && (
        <g stroke="var(--panel-preview-line)" strokeWidth={0.5} opacity={0.35}>
          {Array.from({ length: 9 }, (_, i) => (
            <line key={`v${i}`} x1={step * (i + 1)} y1={0} x2={step * (i + 1)} y2={height} />
          ))}
          {Array.from({ length: 9 }, (_, i) => (
            <line key={`h${i}`} x1={0} y1={step * (i + 1)} x2={width} y2={step * (i + 1)} />
          ))}
        </g>
      )}

      {hex && (
        <g pointerEvents="none">
          {hex.cells
            .filter((c) => c.cov > 0)
            .map((c, i) => (
              <path key={`hc${i}`} d={c.d} fill="#d9822b" opacity={0.06 + 0.4 * c.cov} />
            ))}
          <g fill="none" stroke="var(--panel-preview-line)" strokeWidth={0.5} opacity={0.4}>
            {hex.cells.map((c, i) => (
              <path key={`hl${i}`} d={c.d} />
            ))}
          </g>
          <g transform={`translate(8, ${height - 34})`}>
            <rect
              width={Math.min(width - 16, 360)}
              height={26}
              rx={4}
              fill="var(--surface)"
              opacity={0.92}
            />
            <text
              x={8}
              y={17}
              fontSize={11}
              fill="var(--fg-muted)"
              fontFamily="var(--font-mono)"
            >
              {`헥스 ${hex.cols}열 · 글상자 ${hex.minSize.toFixed(1)}–${hex.maxSize.toFixed(1)}칸²`}
              {hex.nearest !== null ? ` · 최근접 ${hex.nearest.toFixed(1)}칸` : ""}
            </text>
          </g>
        </g>
      )}

      {dir && (
        <g
          pointerEvents="none"
          opacity={0.92}
          transform={`translate(${dir === "ltr" ? 8 : width - 258}, 8)`}
        >
          <rect x={0} y={0} width={250} height={24} rx={4} fill="var(--surface)" />
          <text
            x={dir === "ltr" ? 8 : 242}
            y={17}
            fontSize={13}
            fill="var(--fg-muted)"
            fontFamily="var(--font-mono)"
            textAnchor={dir === "ltr" ? "start" : "end"}
          >
            {dir === "ltr" ? "LTR · 왼쪽 위 → 오른쪽 아래" : "RTL · 오른쪽 위 → 왼쪽 아래"}
          </text>
        </g>
      )}

      {shapes.map((s) => {
        const isSel = s.id === selected;
        // a validator error on this entity: the cut (by its number) or the
        // lettering (by the conti text id the shape was compiled from)
        const bad =
          s.kind === "panel"
            ? badCuts.includes(s.n ?? -1)
            : !!(s.ref && badRefs.includes(s.ref));
        const stroke = bad
          ? "#e5484d"
          : isSel
            ? "var(--primary)"
            : "var(--panel-ink)";
        const sw = bad ? 3 : isSel ? 5 : s.kind === "panel" ? 2 : 2;

        if (s.kind === "panel") {
          return (
            <g key={s.id} data-shape="1" onClick={() => onSelect?.(s)} style={{ cursor: "pointer" }}>
              <rect
                x={s.x}
                y={s.y}
                width={s.w}
                height={s.h}
                fill="rgba(127,127,127,0.10)"
                stroke={showBorders ? stroke : "transparent"}
                strokeWidth={showBorders ? sw : 0}
                strokeDasharray={bad ? "6 4" : undefined}
              />
              {showBorders && (
                <text
                  x={s.x + 10}
                  y={s.y + 24}
                  fontSize={15}
                  fill="var(--fg-muted)"
                  fontFamily="var(--font-mono)"
                >
                  {s.tag}
                  {s.n}
                  {s.role ? ` · ${s.role}` : ""}
                </text>
              )}
              {/* where the reader must see a background or an object: the
                  marker uses the same silhouette formula as the figures -
                  same ink, same opacity, no border or dashed symbol */}
              {showBorders && showFigures && sceneMarkers(s, shapes, width).map((m, i) => (
                <g key={`marker-${i}`}>
                  {m.shape === "bg" ? (
                    <rect
                      x={m.x}
                      y={m.y}
                      width={m.w}
                      height={m.h}
                      fill="var(--fg-muted)"
                      opacity={0.10}
                    />
                  ) : (
                    <polygon
                      points={`${m.x + m.w / 2},${m.y} ${m.x + m.w},${m.y + m.h / 2} ${m.x + m.w / 2},${m.y + m.h} ${m.x},${m.y + m.h / 2}`}
                      fill="var(--fg-muted)"
                      opacity={0.34}
                    />
                  )}
                  <text
                    x={m.shape === "bg" ? m.lx + 34 : m.x + m.w / 2}
                    y={m.shape === "bg" ? m.ly + 11 : m.y + m.h / 2 + 5}
                    fontSize={14}
                    textAnchor="middle"
                    fill="var(--fg)"
                    stroke="var(--surface)"
                    strokeWidth={3}
                    paintOrder="stroke"
                    fontFamily="var(--font-mono)"
                  >
                    {m.label}
                  </text>
                </g>
              ))}
              {/* figures stand where the shot and eyeline put them; a body may
                  run past the frame and is cropped by the cut, not shrunk */}
              {showFigures && s.figures?.length ? (
                <>
                  <defs>
                    <clipPath id={`panel-clip-${s.id}`}>
                      <rect x={s.x} y={s.y} width={s.w} height={s.h} />
                    </clipPath>
                  </defs>
                  <g clipPath={`url(#panel-clip-${s.id})`}>
                    {s.figures.map((f) => {
                      const headR = f.w * 0.17;
                      const cx = f.x + f.w / 2;
                      const top = f.y;
                      const hy = top + headR;
                      const sh = top + headR * 2.3;
                      const hip = top + f.h * 0.6;
                      const foot = top + f.h;
                      const dir = f.facing === "left" ? -1 : f.facing === "right" ? 1 : 0;
                      const mouth = mouthOf(f);
                      return (
                        <g key={f.id} opacity={0.34 * (f.depth ?? 1)} fill="var(--fg-muted)">
                          <circle cx={cx} cy={hy} r={headR} />
                          {/* who it is, on the forehead */}
                          <text
                            x={cx}
                            y={hy - headR * 0.35}
                            textAnchor="middle"
                            fontSize={Math.max(6, headR * 0.25)}
                            fontFamily="var(--font-mono)"
                            fill="var(--fg)"
                            stroke="var(--surface)"
                            strokeWidth={Math.max(1.5, headR * 0.1)}
                            paintOrder="stroke"
                          >
                            {f.id}
                          </text>
                          {/* the mouth: below the nose, the tail's target */}
                          <line
                            x1={mouth.x - headR * 0.22}
                            y1={mouth.y}
                            x2={mouth.x + headR * 0.22}
                            y2={mouth.y}
                            stroke="var(--surface)"
                            strokeWidth={Math.max(1, headR * 0.09)}
                            strokeLinecap="round"
                          />
                          {dir !== 0 && (
                            <polygon
                              points={`${cx + dir * headR * 0.92},${hy - headR * 0.05}
                                       ${cx + dir * headR * 1.3},${hy + headR * 0.28}
                                       ${cx + dir * headR * 0.9},${hy + headR * 0.45}`}
                            />
                          )}
                          <path
                            d={`M ${cx - f.w * 0.3} ${sh}
                                Q ${cx} ${sh - headR * 0.85} ${cx + f.w * 0.3} ${sh}
                                L ${cx + f.w * 0.22} ${hip}
                                L ${cx - f.w * 0.22} ${hip} Z`}
                          />
                          <rect x={cx - f.w * 0.19} y={hip} width={f.w * 0.16} height={foot - hip} rx={f.w * 0.05} />
                          <rect x={cx + f.w * 0.03} y={hip} width={f.w * 0.16} height={foot - hip} rx={f.w * 0.05} />
                        </g>
                      );
                    })}
                  </g>
                </>
              ) : null}
              {showCaptions && (
                <foreignObject
                  x={s.x + 10}
                  y={s.y + (showBorders ? 32 : 8)}
                  width={Math.max(10, s.w - 20)}
                  height={Math.max(10, s.h - (showBorders ? 40 : 16))}
                >
                  <div
                    title={s.caption}
                    style={{
                      font: `${Math.max(8, Math.min(13, s.w / 30))}px/1.35 var(--font-sans)`,
                      color: "var(--fg-muted)",
                      overflow: "hidden",
                      height: "100%",
                      display: "-webkit-box",
                      WebkitLineClamp: 6,
                      WebkitBoxOrient: "vertical",
                    }}
                  >
                    {s.caption}
                  </div>
                </foreignObject>
              )}
            </g>
          );
        }

        /* ------------------------------------------------------ lettering */
        const lines = s.lines?.length ? s.lines : [s.text ?? ""];
        const plain = s.style === "plain";
        // fixed: the box was authored around this size, so the words are not
        // re-fitted to the box. If they overflow, the validator says so.
        const fs = plain ? (s.font ?? bodyFont) * 1.6 : (s.font ?? bodyFont);
        // the conti declares the direction; only a shape that carries no
        // declaration falls back to the tall-box heuristic
        const vertical = s.vertical ?? isVertical(s.h, s.w, lines.length);

        return (
          <g key={s.id} data-shape="1" onClick={() => onSelect?.(s)} style={{ cursor: "pointer" }}>
            {/* the validator's error, over the declared box: visible even when
                the carrier itself is drawn by another layer */}
            {bad && (
              <rect
                x={s.x}
                y={s.y}
                width={s.w}
                height={s.h}
                fill="none"
                stroke="var(--danger)"
                strokeWidth={3}
                strokeDasharray="6 4"
              />
            )}
            {/* the balloon, its outline and its tail are drawn by comicaljs
                in the layer over this page - never by hand here */}

            {/* the words themselves: a fixed size, centred on the carrier.
                When they do not fit they are drawn WHOLE and spill out - a
                broken balloon must look broken and be reported, never be
                silently clipped to the declared box */}
            {/* balloons carry their words inside comicaljs; only plain SFX
                lettering is drawn here */}
            {showLettering && (s.style === "plain" || !s.style) && (() => {
              // the words are wrapped to the box's own width - not to the
              // balloon's shape - and the block is centred top-to-bottom
              const ix = s.w * 0.03;
              const iy = s.h * 0.03;
              // the drawing area is generous around the box so an overflow is
              // visible instead of being cut at the foreignObject edge
              const ox = s.w;
              const oy = s.h;
              return (
                <foreignObject
                  x={s.x + ix - ox}
                  y={s.y + iy - oy}
                  width={Math.max(1, s.w - ix * 2 + ox * 2)}
                  height={Math.max(1, s.h - iy * 2 + oy * 2)}
                  style={{ overflow: "visible" }}
                >
                  <div
                    style={{
                      width: "100%",
                      height: "100%",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      overflow: "visible",
                    }}
                  >
                    <div
                      title={s.text}
                      style={{
                        display: "flex",
                        flexDirection: vertical ? "row" : "column",
                        alignItems: "center",
                        justifyContent: "center",
                        gap: 0,
                        textAlign: "center",
                        font: `${plain ? 900 : 500} ${fs}px/${vertical ? 1.15 : 1.3} var(--font-sans)`,
                        color: "var(--panel-ink)",
                        overflow: "visible",
                        padding: 0,
                        // the balloon's own width is the wrap width: the words
                        // break here, not in the data. `pre-wrap` keeps an
                        // authored break and still wraps a line that is too long.
                        width: s.w,
                        maxWidth: s.w,
                        whiteSpace: "pre-wrap",
                        overflowWrap: "anywhere",
                        wordBreak: "break-word",
                        lineBreak: "strict",
                      }}
                    >
                      {lines.map((l, i) => (
                        <span
                          key={i}
                          style={
                            plain
                              ? {
                                  // sound-effect lettering: a halo so it reads on any art
                                  paintOrder: "stroke",
                                  WebkitTextStroke: `${Math.max(2, fs * 0.12)}px var(--panel-preview-bg)`,
                                  letterSpacing: "0.02em",
                                }
                              : { width: "100%", display: "block" }
                          }
                        >
                          {l}
                        </span>
                      ))}
                    </div>
                  </div>
                </foreignObject>
              );
            })()}

            {/* a plain box has no border, so its own place is shown faintly */}
            {showBorders && plain && isSel && (
              <rect
                x={s.x}
                y={s.y}
                width={s.w}
                height={s.h}
                fill="none"
                stroke={stroke}
                strokeWidth={sw}
                strokeDasharray="6 6"
                opacity={0.9}
              />
            )}
          </g>
        );
      })}

      {/* connected balloons: a long line split into pieces is joined, not
          left as two unrelated balloons */}
      {shapes.filter((s) => s.kind === "text" && s.chain).map((s) => {
        const target = shapes.find((t) => t.kind === "text" && t.ref === s.chain);
        if (!target) return null;
        const ax = s.x + s.w / 2, ay = s.y + s.h / 2;
        const bx = target.x + target.w / 2, by = target.y + target.h / 2;
        const dx = bx - ax, dy = by - ay;
        let p1: [number, number], p2: [number, number];
        if (Math.abs(dx) >= Math.abs(dy)) {
          p1 = [dx > 0 ? s.x + s.w : s.x, ay];
          p2 = [dx > 0 ? target.x : target.x + target.w, by];
        } else {
          p1 = [ax, dy > 0 ? s.y + s.h : s.y];
          p2 = [bx, dy > 0 ? target.y : target.y + target.h];
        }
        return (
          <line
            key={`chain-${s.id}`}
            x1={p1[0]} y1={p1[1]} x2={p2[0]} y2={p2[1]}
            stroke="var(--panel-ink)"
            strokeWidth={3}
            opacity={0.85}
            pointerEvents="none"
          />
        );
      })}

      {order.length > 1 && (
        <g pointerEvents="none">
          {/* the path the eye takes, in reading order */
          }
          {/* the page's reading origin: an empty red ring, no number */}
          {start && (
            <circle
              cx={start.x}
              cy={start.y}
              r={8}
              fill="none"
              stroke="#e5484d"
              strokeWidth={2}
            />
          )}
          <polyline
            points={[
              ...(start ? [`${start.x},${start.y}`] : []),
              ...order.map((o) => `${o.x},${o.y}`),
            ].join(" ")}
            fill="none"
            stroke="#e5484d"
            strokeWidth={1.6}
            strokeDasharray="7 5"
            opacity={0.9}
          />
          {order.map((o, i) => {
            if (i === 0) return null;
            const p = order[i - 1];
            // A row reset goes back to the reading side (RTL: left -> right).
            // That is the required move between cuts, not a reversal. An X is
            // only for a move that doubles back INSIDE one cut.
            if (p.panel === undefined || p.panel !== o.panel) return null;
            const dx = o.x - p.x;
            const dy = o.y - p.y;
            const reversed = dir === "ltr" ? dx < -8 : dx > 8;
            if (!reversed || Math.abs(dx) < Math.abs(dy) * 0.5) return null;
            const mx = (p.x + o.x) / 2;
            const my = (p.y + o.y) / 2;
            return (
              <g key={`rev-${i}`}>
                <line x1={mx - 9} y1={my - 9} x2={mx + 9} y2={my + 9}
                      stroke="#e5484d" strokeWidth={3.5} />
                <line x1={mx - 9} y1={my + 9} x2={mx + 9} y2={my - 9}
                      stroke="#e5484d" strokeWidth={3.5} />
              </g>
            );
          })}
          {order.map((o, i) => (
            <g key={`ord-${i}`}>
              {(o.label === "오브젝트" || o.label === "컷") && (
                <g>
                  <rect
                    x={o.x - 30}
                    y={o.y - 30}
                    width={60}
                    height={60}
                    fill="none"
                    stroke="#e5484d"
                    strokeWidth={1.5}
                    strokeDasharray="4 4"
                  />
                  <text
                    x={o.x}
                    y={o.y + 45}
                    fontSize={11}
                    fill="#e5484d"
                    textAnchor="middle"
                    fontFamily="var(--font-mono)"
                  >
                    {o.label}
                  </text>
                </g>
              )}
              <circle cx={o.x} cy={o.y} r={12} fill="#e5484d" />
              <text
                x={o.x}
                y={o.y + 4}
                fontSize={13}
                fill="#fff"
                textAnchor="middle"
                fontFamily="var(--font-mono)"
              >
                {i + 1}
              </text>
              <title>{`${i + 1}. ${o.label}`}</title>
            </g>
          ))}
        </g>
      )}
      </svg>
      {/* the balloons: comicaljs owns the text, the outline, the shape and the tail */}
      <ComicalBalloons model={model} showLettering={showLettering} />
    </div>
  );
}

/** Where the mouth is: below the nose, on the side the figure faces. */
function mouthOf(f: Figure): { x: number; y: number } {
  const r = f.w * 0.17;
  const cx = f.x + f.w / 2;
  const hy = f.y + r;
  const dir = f.facing === "left" ? -1 : f.facing === "right" ? 1 : 0;
  return { x: cx + dir * r * 0.45, y: hy + r * 0.55 };
}
