import { useEffect, useRef, useState } from "react";
import { Bubble, Comical } from "comicaljs";
import type { Figure, PreviewModel } from "../api";
import { carrierSpec } from "../lib/carriers";

/**
 * Balloons drawn by comicaljs, with the words inside them.
 *
 * Text-first: the words live in the element the library draws around, so the
 * bubble is sized to the text instead of the text being clipped into a box.
 * The declared bbox is the anchor and the wrap width; the height follows the
 * text. If the words make a bubble too big for its cut, the validator reports
 * it and the author splits the line at punctuation. The renderer never
 * shrinks, clips, or re-places the words.
 */
export default function ComicalBalloons({
  model,
  showLettering = true,
  colorCode = false,
}: {
  model: PreviewModel;
  showLettering?: boolean;
  /** colour-code view: balloons drawn blue. A view aid only. */
  colorCode?: boolean;
}) {
  const host = useRef<HTMLDivElement | null>(null);
  // the balloon is drawn in pixels at the current zoom: a resize (zoom, fit,
  // window) must redraw it, or the text and outline drift apart
  const [size, setSize] = useState({ w: 0, h: 0 });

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
    const vr = parent.getBoundingClientRect();
    if (vr.width < 1 || vr.height < 1) return;
    parent.replaceChildren();
    const { width, height } = model;
    const panels = model.shapes.filter((s) => s.kind === "panel");
    const texts = model.shapes.filter(
      (s) => s.kind === "text" && s.style !== "plain",
    );
    const thoughtIds: string[] = [];
    const sx = vr.width / Math.max(1, width);
    const sy = vr.height / Math.max(1, height);
    Bubble.defaultBorderWidth = 0;

    for (const s of texts) {
      const style = styleOf(s);
      const vertical = !!s.vertical;
      const lines = s.lines?.length ? s.lines : [s.text ?? ""];
      const pageFont = s.font ?? Math.max(14, Math.min(40, height / 68));
      // The element is the text itself. The library measures it and draws the
      // bubble around these words. bbox only fixes the left/top and the wrap
      // width; the height is whatever the text needs.
      const el = document.createElement("div");
      el.dataset.balloon = String(s.id);
      el.textContent = lines.join("\n");
      el.style.cssText =
        `position:absolute;left:${(s.x / width) * 100}%;` +
        // +2px is a rounding allowance: at tier S the bbox rounds down by a
        // fraction of a pixel and the final period of a wrapped line can drop
        // to a new line. The bubble is at most 2px wider than its box.
        `top:${(s.y / height) * 100}%;` +
        `width:calc(${(s.w / width) * 100}% + 2px);` +
        `font:500 ${pageFont * sy}px/${vertical ? 1.15 : 1.3} var(--font-sans);` +
        `color:${showLettering ? (colorCode ? "#1d4ed8" : "var(--panel-ink)") : "transparent"};` +
        "text-align:center;white-space:pre-wrap;overflow-wrap:normal;" +
        "word-break:keep-all;line-break:strict;padding:0;";
      if (vertical) el.style.writingMode = "vertical-rl";
      parent.appendChild(el);

      const er = el.getBoundingClientRect();
      const spec = Bubble.getDefaultBubbleSpec(el, style);
      spec.backgroundColors = [colorCode ? "#dbeafe" : "#ffffff"];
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
      if (style === "thought") {
        // leave the library's own thought tail: it roots on the cloud the
        // library actually drew. Overriding it from the text box made the
        // mini-bubbles sit inside the cloud as detached rice grains.
        thoughtIds.push(String(s.id));
      }
      if (style === "speech") {
        if (!spec.tails?.length) {
          spec.tails = [{ tipX: 0, tipY: 0, midpointX: 0, midpointY: 0 }];
        }
        const head = panel?.figures?.find((f) => f.id === s.speaker);
        const tailLen = Math.max(10, 18 * sx);
        const cx = er.left - vr.left + er.width / 2;
        const cy = er.top - vr.top + er.height / 2;
        let dx = 0;
        let dy = 1;
        let target: { x: number; y: number } | null = null;
        let headR = 0;
        if (head) {
          headR = head.w * 0.17;
          // speech: aim at the mouth
          target = mouthOf(head);
          dx = target.x * sx - cx;
          dy = target.y * sy - cy;
        }
        const dlen = Math.hypot(dx, dy) || 1;
        const reach = dlen;
        dx /= dlen;
        dy /= dlen;
        const halfW = Math.max(1, er.width / 2);
        const halfH = Math.max(1, er.height / 2);
        // The bubble is an OVAL, not its bounding rectangle. The tail must start
        // on the drawn outline: the rectangle formula (min(halfW/|dx|,
        // halfH/|dy|)) overshoots by up to 41% on a diagonal, so the tail began
        // outside the bubble and survived only as a 2px notch - the broken
        // right-side tails. This is the radius of the ellipse along (dx, dy).
        // A zero direction (mouth at the bubble centre) has no oval radius: fall
        // back to the short axis. Without the guard it is Infinity and the whole
        // bubble path fails to draw - the balloon disappears.
        const radial = Math.hypot(dx / halfW, dy / halfH);
        const edge = radial > 1e-6
          ? 1 / radial
          : Math.min(halfW, halfH);
        // A tail is a short pointer, not a line drawn to the head. It stops a
        // small gap before the speaker's MOUTH - subtracting the head radius
        // again double-counted the face and collapsed the tail to a 2px nub
        // whenever the figure stood close on the right.
        const headGap = Math.max(12, headR * sy * 0.25);
        const headLimit = head ? reach - headGap : Infinity;
        const floor = edge + Math.max(8, tailLen * 0.5);
        const tip = Math.min(edge + tailLen, Math.max(floor, headLimit));
        const mid = edge + (tip - edge) * 0.45;
        // A non-finite number here (a zero-size box, a mouth on the centre)
        // poisons the whole bubble path and the balloon stops drawing at all.
        // Keep the library's default tail instead of writing a broken one.
        if ([tip, mid, dx, dy].every((n) => Number.isFinite(n))) {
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
    // The library's own fill sits below the page SVG in this editor, so the
    // cloud paper disappears behind the panel. Clone the exact bubble shape
    // into the page SVG, above the panels and below the first caption/text
    // group: the words (in this layer) stay above it.
    const pageSvg = parent.previousElementSibling as SVGSVGElement | null;
    if (pageSvg && pageSvg.tagName?.toLowerCase() === "svg") {
      const oldFills = [...pageSvg.querySelectorAll("[data-balloon-fill]")];
      const anchor =
        [...pageSvg.querySelectorAll("g")].find((g) =>
          g.querySelector("foreignObject"),
        ) ?? null;
      const scaleX = width / Math.max(1, vr.width);
      const scaleY = height / Math.max(1, vr.height);
      const newFills: Element[] = [];
      for (const shape of [
        ...parent.querySelectorAll("svg path, svg polygon"),
      ]) {
        const fill = shape.getAttribute("fill");
        const d = shape.getAttribute("d") ?? "";
        const closed =
          shape.tagName.toLowerCase() === "polygon" || /z\s*$/i.test(d);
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
        newFills.push(g);
        shape.setAttribute("fill", "none");
      }
      for (const n of oldFills) {
        if (n.isConnected && !newFills.includes(n)) n.remove();
      }
    }
    // one visible line: the library exports the outline plus a fill clone. The
    // library's own border width is 0 (so the path lands exactly on the text
    // area), which leaves the paths with no stroke at all - so every outline
    // path is given the page ink here. The fill stays the white paper the
    // words sit on; it is never moved out of this layer.
    for (const shape of parent.querySelectorAll("svg path, svg polygon")) {
      const fill = shape.getAttribute("fill");
      if (fill && fill !== "none") {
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
    };
  }, [model, size, showLettering, colorCode]);

  return (
    <div
      ref={host}
      aria-hidden
      style={{ position: "absolute", inset: 0, pointerEvents: "none", zIndex: 2 }}
    />
  );
}

function styleOf(s: PreviewModel["shapes"][number]): string {
  return carrierSpec(s.style).comical;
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
