import { useEffect, useState } from "react";
import { TIERS } from "../lib/canvas";

/**
 * Pick a layout by looking at it.
 *
 * The catalog is the 79 source main layouts plus our extensions. Each cell is
 * drawn from its own polygons/boxes — no stored preview images — so the same
 * data the page is built with is what the picker shows.
 */

export interface LayoutBox {
  n: number;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface LayoutItem {
  id: string;
  name: string;
  nameEn: string;
  nameJa?: string;
  panels: number;
  detail: boolean;
  pageType: string;
  boxes: LayoutBox[];
  polygons?: number[][][];
  origin?: string;
  frequency?: string;
  usage?: string[];
  diagonal?: boolean;
  family?: string;
  focus?: { n: number; share: number; position?: string };
}

let _layouts: Promise<LayoutItem[]> | null = null;

/** Load the managed catalog plus any legacy layouts still referenced by plans. */
export async function loadLayoutLibrary(): Promise<LayoutItem[]> {
  if (!_layouts) {
    const base = import.meta.env.BASE_URL;
    _layouts = Promise.all([
      fetch(`${base}layout-catalog.json`)
        .then((r) => (r.ok ? r.json() : []))
        .catch(() => []),
      fetch(`${base}layouts.json`)
        .then((r) => r.json())
        .catch(() => []),
    ]).then(([catalog, legacy]) => {
      const map = new Map<string, LayoutItem>();
      for (const x of legacy as LayoutItem[]) map.set(x.id, x);
      for (const x of catalog as LayoutItem[]) map.set(x.id, x);
      return [...map.values()];
    });
  }
  return _layouts;
}

async function loadPickableLibrary(): Promise<LayoutItem[]> {
  const rows = await loadLayoutLibrary();
  return rows
    .filter((x) => x.origin)
    .sort((a, b) => {
      const main = (a.origin === "source" ? 0 : 1) - (b.origin === "source" ? 0 : 1);
      return main || a.panels - b.panels || a.id.localeCompare(b.id);
    });
}

export default function LayoutPicker({
  split,
  panels,
  value,
  onPick,
}: {
  /** what this page is doing — an even order, or one subject it carries */
  split: "even" | "single";
  panels: number;
  value: string;
  onPick: (id: string) => void;
}) {
  const [rows, setRows] = useState<LayoutItem[]>([]);
  const [pg, setPg] = useState(0);
  const [extensions, setExtensions] = useState(false);

  useEffect(() => {
    loadPickableLibrary().then(setRows).catch(() => setRows([]));
  }, []);

  const fits = (r: LayoutItem) =>
    r.panels === panels &&
    r.pageType === split &&
    (extensions || r.origin === "source");
  const shown = rows.filter(fits);
  const PER = 12;
  const pages = Math.max(1, Math.ceil(shown.length / PER));
  const page = Math.min(pg, pages - 1);
  const slice = shown.slice(page * PER, page * PER + PER);

  if (shown.length === 0) {
    return (
      <p className="muted" style={{ fontSize: "var(--text-sm)", margin: 0 }}>
        컷 {panels}개 · {split === "even" ? "균등 분할" : "한 컷 중심"} 조건의 배치가 없습니다.
        컷 수를 바꾸거나 {extensions ? "" : "확장 풀을 켜"} 보세요.
      </p>
    );
  }

  return (
    <div className="stack" style={{ gap: "var(--s-3)" }}>
      <div className="between">
        <span className="muted" style={{ fontSize: "var(--text-sm)" }}>
          {split === "even"
            ? "균등 페이지 — 컷이 고르게 이어집니다"
            : "포커스 페이지 — 한 컷이 장면을 담습니다"}{" "}
          · 컷 {panels}개 · 총 {shown.length}종
        </span>
        <div className="row" style={{ gap: "var(--s-2)" }}>
          <button
            className="btn"
            style={{ minHeight: 30 }}
            aria-pressed={extensions}
            onClick={() => {
              setExtensions(!extensions);
              setPg(0);
            }}
          >
            {extensions ? "확장 숨김" : "확장 포함"}
          </button>
          <button className="btn" style={{ minHeight: 30 }} onClick={() => setPg(Math.max(0, page - 1))} disabled={page <= 0}>
            ◀
          </button>
          <span className="muted" style={{ fontSize: "var(--text-sm)" }}>
            {page + 1}/{pages}
          </span>
          <button className="btn" style={{ minHeight: 30 }} onClick={() => setPg(Math.min(pages - 1, page + 1))} disabled={page >= pages - 1}>
            ▶
          </button>
        </div>
      </div>

      <div className="layout-grid">
        {slice.map((r) => (
          <button
            key={r.id}
            className="layout-cell"
            aria-pressed={value === r.id}
            title={`${r.id} · ${r.frequency ?? ""}${r.origin === "extension" ? " · 확장" : ""}`}
            onClick={() => onPick(r.id)}
          >
            <Thumb boxes={r.boxes} polygons={r.polygons} />
            <span className="layout-name">{r.id}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** The page as polygons (or boxes) in reading order. */
export function Thumb({ boxes, polygons }: { boxes: LayoutBox[]; polygons?: number[][][] }) {
  const W = 1000;
  const H = 1500;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ display: "block" }} role="img">
      <rect x={0} y={0} width={W} height={H} fill="var(--panel-preview-bg)" rx={8} />
      {boxes.map((b, i) => {
        const poly = polygons?.[i];
        const points = poly && poly.length >= 3
          ? poly.map(([x, y]) => `${x},${y}`).join(" ")
          : null;
        const first = b.n === 1;
        return (
          <g key={b.n}>
            {points ? (
              <polygon
                points={points}
                fill="var(--surface-2)"
                stroke={first ? "var(--primary)" : "var(--panel-preview-line)"}
                strokeWidth={first ? 8 : 6}
              />
            ) : (
              <rect
                x={b.x * W}
                y={b.y * H}
                width={b.w * W}
                height={b.h * H}
                fill="var(--surface-2)"
                stroke={first ? "var(--primary)" : "var(--panel-preview-line)"}
                strokeWidth={first ? 8 : 6}
              />
            )}
            <text
              x={(b.x + b.w / 2) * W}
              y={(b.y + b.h / 2) * H + 24}
              fontSize={64}
              fontWeight={700}
              textAnchor="middle"
              fill="var(--fg)"
              style={{ pointerEvents: "none" }}
            >
              {b.n}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export { TIERS };
