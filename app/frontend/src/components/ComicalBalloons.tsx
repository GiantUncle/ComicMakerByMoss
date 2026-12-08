import { useEffect, useRef, useState } from "react";
import { Bubble, Comical } from "comicaljs";
import type { Figure, PreviewModel } from "../api";
import { carrierSpec } from "../lib/carriers";

type Ratio = { rw: number; rh: number };

/**
 * Balloons drawn by comicaljs, over the page.
 *
 * The declared B-box is truth: the outline that ends up on screen is exactly
 * that box, at that position, with the library's own tail. The library sizes
 * a speech balloon around the element it is given (the element is its text
 * area), so the element's size is solved backwards from the box by measuring
 * what the library actually draws - no transform is ever applied to the drawn
 * shapes, so nothing is stretched and the tail keeps its shape.
 */
export default function ComicalBalloons({ model }: { model: PreviewModel }) {
  const host = useRef<HTMLDivElement | null>(null);
  // the balloon is drawn in pixels at the current zoom: a resize (zoom, fit,
  // window) must redraw it, or the outline drifts off the declared box
  const [size, setSize] = useState({ w: 0, h: 0 });
  // how much element the library needs per pixel of balloon box. It depends
  // on the shape and the box's proportions, not on the zoom, so it is solved
  // once per model and reused on every redraw.
  const solved = useRef<{ key: string; map: Map<string, Ratio> } | null>(null);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      const r = entry.contentRect;
      setSize((s) =>
        Math.abs(s.w - r.width) > 0.5 || Math.abs(s.h - r.height) > 0.5
          ? { w: r.width, h: r.height }
          : s,
      );
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const parent = host.current;
    if (!parent) return;
    parent.replaceChildren();
    // the white fill clones live in the page SVG (behind the words), which
    // React owns. Remove last render's clones first, or they stamp onto the
    // next page when the model changes.
    const pageSvg = parent.previousElementSibling as SVGSVGElement | null;
    if (pageSvg && pageSvg.tagName?.toLowerCase() === "svg") {
      pageSvg.querySelectorAll("[data-balloon-fill]").forEach((n) => n.remove());
    }
    const { width, height } = model;
    const panels = model.shapes.filter((s) => s.kind === "panel");
    const texts = model.shapes.filter(
      (s) => s.kind === "text" && s.style !== "plain",
    );
    const thoughtIds: string[] = [];
    const vr = parent.getBoundingClientRect();
    const sx = vr.width / Math.max(1, width);
    const sy = vr.height / Math.max(1, height);
    // the library offsets a caption's outline by its border thickness. The
    // B-box is truth, so the outline is built with no border and the line is
    // painted below - every shape then lands exactly on its declared box.
    Bubble.defaultBorderWidth = 0;

    const key =
      `${Math.round(width)}x${Math.round(height)}|` +
      texts
        .map(
          (s) =>
            `${s.id}:${s.style}:${Math.round(s.w * 10) / 10}x` +
            `${Math.round(s.h * 10) / 10}`,
        )
        .join(",");
    if (!solved.current || solved.current.key !== key) {
      const map = new Map<string, Ratio>();
      for (const s of texts) {
        const style = styleOf(s);
        // the probe must be measured in the same pixels the library draws in
        // (the screen box), not in page units: mixing them made the solved
        // ratio swallow the page zoom and the balloon came out at a fraction
        // of its declared box at tiers away from 1:1
        const bw = s.w * sx;
        const bh = s.h * sy;
        let cw = bw;
        let ch = bh;
        for (let i = 0; i < 3; i++) {
          const drawn = measure(parent, style, cw, ch);
          if (!drawn || drawn.w < 1 || drawn.h < 1) break;
          cw *= bw / drawn.w;
          ch *= bh / drawn.h;
        }
        map.set(String(s.id), { rw: cw / Math.max(1, bw), rh: ch / Math.max(1, bh) });
      }
      solved.current = { key, map };
    }
    const ratios = solved.current.map;

    for (const s of texts) {
      const style = styleOf(s);
      const ratio = ratios.get(String(s.id)) ?? { rw: 1, rh: 1 };
      // the element is the balloon's text area; it is centred on the box, so
      // the balloon the library draws around it is centred on the box too
      const ew = s.w * ratio.rw;
      const eh = s.h * ratio.rh;
      const ex = s.x + (s.w - ew) / 2;
      const ey = s.y + (s.h - eh) / 2;
      const el = document.createElement("div");
      el.dataset.balloon = String(s.id);
      el.style.cssText =
        `position:absolute;left:${(ex / width) * 100}%;` +
        `top:${(ey / height) * 100}%;width:${(ew / width) * 100}%;` +
        `height:${(eh / height) * 100}%;`;
      parent.appendChild(el);
      const spec = Bubble.getDefaultBubbleSpec(el, style);
      spec.backgroundColors = ["#ffffff"];
      spec.shadowOffset = 0;
      const panel = panels
        .filter((p) =>
          Math.min(s.x + s.w, p.x + p.w) - Math.max(s.x, p.x) > 0 &&
          Math.min(s.y + s.h, p.y + p.h) - Math.max(s.y, p.y) > 0,
        )
        .sort((a, b) => a.w * a.h - b.w * b.h)[0];
      // both tails come from comicaljs: a speech tail at the mouth, a thought
      // tail (mini-bubbles) at the head. The library's thought tail lets its
      // first mini-bubble overlap the cloud, which doubles the outline; the
      // overlap is masked against the cloud shape after the draw, so the
      // library's own tail is used unchanged.
      if (style === "speech" || style === "thought") {
        if (!spec.tails?.length) {
          spec.tails = [{ tipX: 0, tipY: 0, midpointX: 0, midpointY: 0 }];
        }
        const head =
          panel?.figures?.find((f) => f.id === s.speaker) ??
          panel?.figures?.[0];
        const tailLen = Math.max(10, 18 * sx);
        const cx = (s.x + s.w / 2) * sx;
        const cy = (s.y + s.h / 2) * sy;
        let dx = 0;
        let dy = 1;
        let target: { x: number; y: number } | null = null;
        let headR = 0;
        if (head) {
          headR = head.w * 0.17;
          // thought: aim at the head centre but cap the trail length below;
          // speech: aim at the mouth
          target =
            style === "thought"
              ? { x: head.x + head.w / 2, y: head.y + headR }
              : mouthOf(head);
          dx = target.x * sx - cx;
          dy = target.y * sy - cy;
        }
        const dlen = Math.hypot(dx, dy) || 1;
        const reach = dlen;
        dx /= dlen;
        dy /= dlen;
        const halfW = Math.max(1, (s.w * sx) / 2);
        const halfH = Math.max(1, (s.h * sy) / 2);
        const edge = Math.min(
          Math.abs(dx) > 1e-4 ? halfW / Math.abs(dx) : Infinity,
          Math.abs(dy) > 1e-4 ? halfH / Math.abs(dy) : Infinity,
        );
        if (style === "thought" && target) {
          thoughtIds.push(String(s.id));
          // near the head, stop at its outline; far away, stop after a fixed
          // trail length instead of stretching all the way across the page
          const boundary = reach - headR * sy * 1.05;
          const cap = Math.max(30, Math.min(90, s.h * sy * 0.9));
          const tipDist = Math.max(edge + 2, Math.min(boundary, edge + cap));
          spec.tails[0] = {
            ...spec.tails[0],
            tipX: cx + dx * tipDist,
            tipY: cy + dy * tipDist,
            midpointX: cx + dx * (edge + (tipDist - edge) * 0.55),
            midpointY: cy + dy * (edge + (tipDist - edge) * 0.55),
            autoCurve: true,
          };
        } else {
          const tip = edge + tailLen;
          const mid = edge + tailLen * 0.45;
          spec.tails[0] = {
            ...spec.tails[0],
            tipX: cx + dx * tip,
            tipY: cy + dy * tip,
            midpointX: cx + dx * mid,
            midpointY: cy + dy * mid,
            autoCurve: true,
          };
        }
      }
      new Bubble(el).setBubbleSpec(spec);
    }
    Comical.startEditing([parent]);
    Comical.update(parent);
    Comical.stopEditing();
    // comical's fill clone is the exact carrier shape. Move it into the page
    // SVG just before the words, so the white paper is the balloon's own
    // silhouette and never covers the lettering; the outline stays above.
    if (pageSvg && pageSvg.tagName?.toLowerCase() === "svg") {
      const textGroups = [...pageSvg.querySelectorAll("g")].filter(
        (g) => g.querySelector("foreignObject"),
      );
      const anchor = textGroups[0] ?? null;
      const scaleX = width / Math.max(1, vr.width);
      const scaleY = height / Math.max(1, vr.height);
      for (const shape of [
        ...parent.querySelectorAll("svg path, svg polygon"),
      ]) {
        const fill = shape.getAttribute("fill");
        const d = shape.getAttribute("d") ?? "";
        const closed =
          shape.tagName.toLowerCase() === "polygon" || /z\s*$/i.test(d);
        // a thought cloud is a curved outline that may not end in Z; fill it
        // too, while straight tail lines are left as strokes
        const curved = /[CQAST]/i.test(d);
        if ((!fill || fill === "none") && !closed && !curved) continue;
        const g = document.createElementNS(
          "http://www.w3.org/2000/svg",
          "g",
        );
        g.setAttribute("transform", `scale(${scaleX},${scaleY})`);
        g.setAttribute("data-balloon-fill", "1");
        const clone = shape.cloneNode(true) as SVGElement;
        clone.setAttribute("fill", "#ffffff");
        clone.setAttribute("fill-rule", "nonzero");
        clone.removeAttribute("stroke");
        g.appendChild(clone);
        pageSvg.insertBefore(g, anchor);
        // the original stays in the balloon layer as the outline: clear its
        // fill (the white clone is already behind the words) and let the
        // stroke pass below paint the line
        shape.setAttribute("fill", "none");
      }
    }
    // one visible line: the library exports the outline plus a fill clone. The
    // library's own border width is 0 (so the path lands exactly on the B-box),
    // which leaves the paths with no stroke at all - so every outline path is
    // given the page ink here. A fill clone shares the outline's geometry, so
    // stroking it too only draws the same line again, never a second, inset
    // one. No transform is applied - the outline sits on the declared B-box and
    // the tail is the library's own.
    for (const shape of parent.querySelectorAll("svg path, svg polygon")) {
      const fill = shape.getAttribute("fill");
      if (fill && fill !== "none") {
        // the library's own fill clone: keep it white so the carrier's paper
        // is the exact balloon shape, and leave the outline to the other path
        shape.setAttribute("fill", "#ffffff");
        shape.removeAttribute("stroke");
      } else {
        shape.setAttribute("fill", "none");
        shape.setAttribute("stroke", "var(--panel-ink)");
        shape.setAttribute("stroke-width", "1.5");
      }
    }

    // The library draws a thought tail above the cloud, so its first mini-
    // bubble shows through the cloud outline. The tail is kept exactly as the
    // library drew it; only its layer is corrected - the tail goes under the
    // bubble, so the cloud's own fill and outline cover the join, exactly as a
    // speech balloon's bubble covers its tail root.
    if (thoughtIds.length) layerThoughtTails(parent, thoughtIds);

    return () => {
      try {
        Comical.stopEditing();
      } catch {
        // already stopped
      }
      // a stale white fill would stamp onto the next page
      if (pageSvg && pageSvg.tagName?.toLowerCase() === "svg") {
        pageSvg.querySelectorAll("[data-balloon-fill]").forEach((n) => n.remove());
      }
    };
  }, [model, size]);

  return (
    <div
      ref={host}
      aria-hidden
      style={{ position: "absolute", inset: 0, pointerEvents: "none" }}
    />
  );
}

function styleOf(s: PreviewModel["shapes"][number]): string {
  return carrierSpec(s.style).comical;
}

/**
 * Draws one balloon with no tail in a throwaway layer and returns the size of
 * the outline the library actually produces for an element of w x h.
 */
function measure(
  host: HTMLElement,
  style: string,
  w: number,
  h: number,
): { w: number; h: number } | null {
  const probe = document.createElement("div");
  probe.style.cssText =
    "position:absolute;left:-20000px;top:0;width:100%;height:100%;";
  const el = document.createElement("div");
  el.style.cssText =
    `position:absolute;left:0;top:0;width:${Math.max(1, w)}px;` +
    `height:${Math.max(1, h)}px;`;
  el.dataset.balloon = "probe";
  probe.appendChild(el);
  host.appendChild(probe);
  try {
    const spec = Bubble.getDefaultBubbleSpec(el, style);
    spec.backgroundColors = ["rgba(255,255,255,0)"];
    spec.shadowOffset = 0;
    spec.tails = [];
    new Bubble(el).setBubbleSpec(spec);
    Comical.startEditing([probe]);
    Comical.update(probe);
    Comical.stopEditing();
    const shapes = [...probe.querySelectorAll("svg path, svg polygon")].map(
      (p) => p.getBoundingClientRect(),
    );
    if (!shapes.length) return null;
    const l = Math.min(...shapes.map((r) => r.left));
    const t = Math.min(...shapes.map((r) => r.top));
    const r = Math.max(...shapes.map((x) => x.right));
    const b = Math.max(...shapes.map((x) => x.bottom));
    return { w: r - l, h: b - t };
  } finally {
    probe.remove();
  }
}

/**
 * Where the mouth is: below the nose, on the side the figure faces. */
function mouthOf(f: Figure): { x: number; y: number } {
  const r = f.w * 0.17;
  const cx = f.x + f.w / 2;
  const hy = f.y + r;
  const dir = f.facing === "left" ? -1 : f.facing === "right" ? 1 : 0;
  return { x: cx + dir * r * 0.45, y: hy + r * 0.55 };
}

/**
 * comicaljs draws a thought tail's mini-bubbles in the upper layer, so one of
 * them is painted over the cloud and doubles the outline. The tail itself is
 * left untouched (its shape, count and curve are the library's); it is moved
 * below the bubble's own fill and outline. The cloud then covers the join the
 * same way a speech bubble covers its tail root.
 */
function layerThoughtTails(host: HTMLElement, ids: string[]): void {
  for (const id of ids) {
    const el = host.querySelector(`[data-balloon="${id}"]`);
    if (!el) continue;
    const paths = [...el.querySelectorAll("svg path")] as SVGPathElement[];
    if (paths.length < 2) continue;
    const area = (p: SVGPathElement) => {
      try {
        const b = p.getBBox();
        return Math.max(0, b.width * b.height);
      } catch {
        return 0;
      }
    };
    const areas = new Map(paths.map((p) => [p, area(p)]));
    const maxArea = Math.max(...areas.values());
    if (maxArea <= 0) continue;
    // the cloud (and its fill clone) are the large paths; the mini-bubbles are
    // the small ones
    const main = paths.find((p) => (areas.get(p) ?? 0) >= maxArea * 0.5);
    if (!main || !main.parentNode) continue;
    for (const p of paths) {
      if (p === main) continue;
      if ((areas.get(p) ?? 0) >= maxArea * 0.5) continue;
      // move the tail path under the first large (bubble) path
      main.parentNode.insertBefore(p, main);
    }
  }
}
