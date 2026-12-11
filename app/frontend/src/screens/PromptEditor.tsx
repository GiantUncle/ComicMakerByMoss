import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api, type Lang, type PanelMeta, type PreviewModel } from "../api";
import { loadLayoutLibrary, type LayoutItem } from "../components/LayoutPicker";
import ManuscriptPreview from "../components/ManuscriptPreview";
import TierPicker from "../components/TierPicker";
import { EmptyState, Note } from "../components/ui";

/**
 * Step 5 (manga) — the layout page.
 *
 * Three columns, the way an image editor is laid out:
 *
 *   pages   every page of the episode, vertically, so the whole manuscript is
 *           visible at once and the page being worked on is one glance away
 *   page    the selected page, large, drawn from the compiled prompt: panel
 *           boxes, balloons with their tails, lettering boxes, and a rough
 *           figure silhouette for each character the conti puts in a cut
 *   side    the levers (language, resolution), the prompt and negative, and the
 *           cuts' reading jobs with what each one is for
 *
 * No block stepper and no page buttons: the list IS the navigation.
 */

type PageData = {
  prompt: string;
  negative?: string;
  preview: PreviewModel;
  panels?: PanelMeta[];
  layout?: { template_id?: string; reading?: string };
  layout_meta?: {
    name?: string;
    usage?: string[];
    frequency?: string;
    page_types?: string[];
    origin?: string;
    family?: string;
  };
  page_type?: string;
  reading?: string;
  split?: string;
  panel_count: number;
};

const LANGS: { id: Lang; label: string }[] = [
  { id: "ko", label: "KO" },
  { id: "en", label: "EN" },
  { id: "ja", label: "JA" },
];

/** The page's layout as a drawing — the boxes the page actually has, not a
 *  "4컷" label. Text is drawn as small filled boxes under the panels, so a
 *  glance at the list tells you what the reader will see. */
function PageThumb({ page }: { page?: PageData }) {
  if (!page) {
    return <span className="prompt-page-thumb prompt-page-thumb--empty" aria-hidden />;
  }
  const { width, height, shapes } = page.preview;
  const panels = shapes.filter((s) => s.kind === "panel");
  const texts = shapes.filter((s) => s.kind === "text");
  const line = Math.max(1.5, width * 0.005);
  return (
    <svg
      className="prompt-page-thumb"
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="xMidYMid meet"
      aria-hidden
    >
      <rect x={0} y={0} width={width} height={height} fill="var(--surface)" />
      {panels.map((s) => (
        <rect
          key={`p-${s.id}`}
          x={s.x} y={s.y} width={s.w} height={s.h}
          fill="none" stroke="var(--fg-muted)" strokeWidth={line}
        />
      ))}
      {texts.map((s) => (
        <rect
          key={`t-${s.id}`}
          x={s.x} y={s.y} width={s.w} height={s.h}
          rx={Math.min(s.w, s.h) * 0.35}
          fill="var(--fg-muted)" opacity={0.28}
        />
      ))}
    </svg>
  );
}

/** The reading jobs a cut can do, and why it is worth knowing. */
const PURPOSE: Record<string, { label: string; hint: string }> = {
  background: { label: "배경", hint: "페이지 전체를 덮는 배경 프레임 — 안에 작은 컷들이 떠 있다" },
  focus: { label: "강조", hint: "見せゴマ — 이 페이지에서 가장 큰, 시선이 머무는 컷" },
  establish: { label: "설정", hint: "장소를 먼저 보여주는 와이드 컷 — 독자가 공간을 잡고 들어간다" },
  action: { label: "행동", hint: "동작·사건이 일어나는 컷" },
  dialogue: { label: "대사", hint: "말풍선이 있는 컷" },
  reaction: { label: "리액션", hint: "얼굴·감정을 붙잡는 클로즈업 계열" },
  insert: { label: "디테일", hint: "사물·손·눈 같은 인서트 — 다음 컷이 가리킬 증거" },
  silent: { label: "침묵", hint: "글자 없는 컷 — 독자가 빈틈을 채운다" },
  hook: { label: "넘김", hint: "引き/メクリ — 페이지를 넘기게 만드는 마지막 컷" },
};

const SHOW_DEFAULTS = {
  borders: true,
  lettering: true,
  captions: false,
  grid: false,
  hex: false,
  figures: true,
  order: false,
  colorcode: false,
};
type ShowState = typeof SHOW_DEFAULTS;
const SHOW_KEY = "comicmaker.promptEditor.show.v1";

export default function PromptEditor({
  slug,
  ep,
  pages,
  lang,
  onLang,
  tier,
  onTier,
  onChanged,
  follow,
}: {
  slug: string;
  ep: string;
  pages: number;
  lang: Lang;
  onLang: (l: Lang) => void;
  tier: string;
  onTier: (t: string) => void;
  onChanged?: () => void;
  follow?: { page: number; nonce: number } | null;
}) {
  const total = Math.max(1, pages);
  const [current, setCurrent] = useState(1);
  const [cache, setCache] = useState<Record<number, PageData>>({});
  const [failed, setFailed] = useState<Record<number, string>>({});
  const [loading, setLoading] = useState(false);
  const [compiling, setCompiling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [show, setShow] = useState<ShowState>(() => {
    try {
      const raw = localStorage.getItem(SHOW_KEY);
      if (raw) return { ...SHOW_DEFAULTS, ...JSON.parse(raw) };
    } catch {
      // a corrupt preference must not stop the editor: fall back to defaults
    }
    return SHOW_DEFAULTS;
  });
  // the toolbar's on/off state is the reader's last view: keep it across a
  // reload instead of resetting to the defaults
  useEffect(() => {
    try {
      localStorage.setItem(SHOW_KEY, JSON.stringify(show));
    } catch {
      // storage full or blocked: the editor still works for this session
    }
  }, [show]);
  const [lib, setLib] = useState<Map<string, LayoutItem>>(new Map());
  useEffect(() => {
    loadLayoutLibrary()
      .then((items) => setLib(new Map(items.map((it) => [it.id, it]))))
      .catch(() => setLib(new Map()));
  }, []);
  const [zoom, setZoom] = useState(1);
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const pageRef = useRef<HTMLDivElement | null>(null);
  // where the cursor is on the page when the wheel turns: the same point must
  // stay under the cursor after the zoom
  const anchor = useRef<{ fx: number; fy: number; mx: number; my: number } | null>(null);
  const drag = useRef<{ x: number; y: number; panX: number; panY: number; moved: boolean } | null>(null);
  const [dragging, setDragging] = useState(false);
  // the page is moved by dragging (a transform), not by scrolling a strip:
  // it can go anywhere on the board, in every direction
  const [pan, setPan] = useState({ x: 0, y: 0 });
  // the visible board, measured: the page is sized from it and the margin
  // around the page is what makes it draggable in the first place
  const [board, setBoard] = useState({ w: 0, h: 0 });

  useEffect(() => {
    const el = canvasRef.current;
    if (!el) return;
    const measure = () => setBoard({ w: el.clientWidth, h: el.clientHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [current, loading]);

  // wheel over the page zooms it at the cursor, like an image editor. The
  // listener is attached by hand (React's wheel handler is passive, so it
  // cannot preventDefault) and the ref callback is what guarantees it is on
  // the element the moment it exists.
  const onWheelRef = useRef<(e: WheelEvent) => void>(() => {});
  onWheelRef.current = (e: WheelEvent) => {
    e.preventDefault();
    const el = canvasRef.current;
    const page = pageRef.current;
    if (el && page) {
      const pr = page.getBoundingClientRect();
      const er = el.getBoundingClientRect();
      anchor.current = {
        fx: (e.clientX - pr.left) / Math.max(1, pr.width),
        fy: (e.clientY - pr.top) / Math.max(1, pr.height),
        mx: e.clientX - er.left,
        my: e.clientY - er.top,
      };
    }
    const factor = e.deltaY < 0 ? 1.1 : 1 / 1.1;
    setZoom((z) => Math.min(4, Math.max(0.5, z * factor)));
  };
  const wheelListener = useRef((e: WheelEvent) => onWheelRef.current(e));
  const setCanvas = useCallback((el: HTMLDivElement | null) => {
    if (canvasRef.current) canvasRef.current.removeEventListener("wheel", wheelListener.current);
    canvasRef.current = el;
    if (el) el.addEventListener("wheel", wheelListener.current, { passive: false });
  }, []);

  // zoom keeps the point under the cursor fixed: the board is shifted by
  // exactly the distance the anchored point drifted, never re-centred
  useLayoutEffect(() => {
    const el = canvasRef.current;
    const page = pageRef.current;
    const a = anchor.current;
    if (!el || !page || !a) return;
    const pr = page.getBoundingClientRect();
    const er = el.getBoundingClientRect();
    const dx = a.mx - (pr.left - er.left + a.fx * pr.width);
    const dy = a.my - (pr.top - er.top + a.fy * pr.height);
    anchor.current = null;
    if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5) {
      setPan((p) => ({ x: p.x + dx, y: p.y + dy }));
    }
  }, [zoom]);

  // a newly opened page starts centred
  useEffect(() => {
    setPan({ x: 0, y: 0 });
  }, [current]);

  const zoomAt = (factor: number) => {
    const el = canvasRef.current;
    const page = pageRef.current;
    if (el && page) {
      const pr = page.getBoundingClientRect();
      const er = el.getBoundingClientRect();
      const mx = er.width / 2;
      const my = er.height / 2;
      anchor.current = {
        fx: (er.left + mx - pr.left) / Math.max(1, pr.width),
        fy: (er.top + my - pr.top) / Math.max(1, pr.height),
        mx,
        my,
      };
    }
    setZoom((z) => Math.min(4, Math.max(0.5, z * factor)));
  };

  // Every page once, in parallel: the list can then show each page's cuts  // before it is opened. A page with no compiled prompt stays out of the cache
  // and reads as "아직 없음" instead of breaking the screen.
  useEffect(() => {
    if (!slug || !ep) return;
    let alive = true;
    setCache({});
    setFailed({});
    setLoading(true);
    setError(null);
    const all = Array.from({ length: total }, (_, i) => i + 1);
    Promise.allSettled(
      all.map(async (p) => {
        try {
          const d = await api.pagePreview(slug, ep, p, lang, tier);
          if (alive) setCache((c) => ({ ...c, [p]: d }));
        } catch (e) {
          if (alive) setFailed((f) => ({ ...f, [p]: String(e) }));
        }
      }),
    ).finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [slug, ep, total, lang, tier]);

  const data = cache[current] ?? null;
  const pageFailed = failed[current] ?? null;

  type PageVerify = {
    errors: number;
    warnings: number;
    unchecked: number;
    texts: string[];
    cuts: number[];
  };
  const [verifyCounts, setVerifyCounts] = useState<Record<number, PageVerify>>({});
  const [verifyTotals, setVerifyTotals] = useState<{ errors: number; warnings: number } | null>(null);
  const [verifyProblem, setVerifyProblem] = useState<string | null>(null);
  const [verifyNonce, setVerifyNonce] = useState(0);

  // the validator's issues, per page. Errors, warnings and "not checked"
  // (stale/missing artifacts) are all surfaced - an unchecked page is not a
  // clean page, and a checker failure is not a 0.
  useEffect(() => {
    if (!slug || !ep) return;
    let alive = true;
    api
      .verifyRun(slug, ep)
      .then((v) => {
        if (!alive) return;
        const byPage: Record<number, PageVerify> = {};
        const problems: string[] = [];
        if (Array.isArray(v.problems)) problems.push(...v.problems);
        for (const part of Object.values(v.parts || {})) {
          if (!part.ok) problems.push(`${(part as any).script || "checker"}: 검사 실패`);
          for (const i of part.issues || []) {
            const level = String((i as any).level || (i as any).severity || "");
            const code = String((i as any).code || "");
            const where = String((i as any).where || "");
            // the validation core now sends `page`; the regex is only a
            // fallback for older checker output
            const explicit = (i as any).page;
            const pm = where.match(/page[-\s](\d+)/) || where.match(/^p(\d+)-/);
            const page = typeof explicit === "number"
              ? explicit
              : pm ? Number(pm[1]) : 0;
            const entry = (byPage[page] ??= {
              errors: 0, warnings: 0, unchecked: 0, texts: [], cuts: [],
            });
            const unchecked = /(not-checked|stale|missing)/i.test(code);
            if (level === "error") {
              entry.errors += 1;
              for (const id of where.match(/p\d+-[A-Za-z0-9-]+/g) ?? []) entry.texts.push(id);
              const cm = where.match(/panel (\d+)/);
              if (cm) entry.cuts.push(Number(cm[1]));
            } else if (unchecked) {
              entry.unchecked += 1;
            } else {
              entry.warnings += 1;
            }
          }
        }
        setVerifyCounts(byPage);
        setVerifyTotals({
          errors: Number((v as any).error_count) || 0,
          warnings: Number((v as any).warning_count) || 0,
        });
        setVerifyProblem(problems.length ? problems.join(" · ") : null);
      })
      .catch((e) => {
        if (!alive) return;
        setVerifyCounts({});
        setVerifyTotals(null);
        setVerifyProblem(`검증 실패: ${String(e).slice(0, 160)}`);
      });
    return () => {
      alive = false;
    };
  }, [slug, ep, verifyNonce]);

  // the live feed says which page a write touched - a stage, an agent or a
  // script editing the files: open that page and read it again. No polling:
  // the event is the trigger.
  useEffect(() => {
    if (!follow || follow.page < 1 || follow.page > total) return;
    const page = follow.page;
    setCurrent(page);
    // a write (MCP, stage, agent) means the page AND its verification are
    // stale: read both again, so a new error is never left invisible
    setVerifyNonce((n) => n + 1);
    let alive = true;
    void api
      .pagePreview(slug, ep, page, lang, tier)
      .then((d) => {
        if (alive) setCache((c) => ({ ...c, [page]: d }));
      })
      .catch(() => {
        // a page caught mid-write may not compile: keep the last good one
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [follow?.nonce, follow?.page]);

  // the prompt's panel boxes carry the figures the conti put in them
  const model = useMemo(() => {
    if (!data) return null;
    const byN = new Map((data.panels ?? []).map((m) => [m.n, m]));
    return {
      ...data.preview,
      shapes: data.preview.shapes.map((s) => {
        if (s.kind !== "panel" || !s.n) return s;
        const meta = byN.get(s.n);
        const role = (meta?.purposes ?? [])
          .map((p) => PURPOSE[p]?.label ?? p)
          .join(" · ");
        return { ...s, figures: meta?.figures ?? [], beats: meta?.beats ?? [], bg: meta?.bg ?? "", object_at: meta?.object_at, object_scale: meta?.object_scale, ref_ids: meta?.ref_ids ?? [], dialogue: meta?.dialogue ?? [], shot: meta?.shot ?? undefined, angle: meta?.angle ?? undefined, characters: meta?.characters ?? [], role };
      }),
    };
  }, [data]);

  // fit the whole sheet inside the board: width AND height, so at the
  // default zoom the page never spills past the bottom of the work area
  const fitZoom = () => {
    const w = board.w || 600;
    const h = board.h || 600;
    const aspect = model && model.width ? model.height / model.width : 1408 / 992;
    const z = Math.min((w * 0.92) / (w * 0.8), ((h * 0.92) / aspect) / (w * 0.8));
    setPan({ x: 0, y: 0 });
    setZoom(Math.min(4, Math.max(0.5, z)));
  };

  // a newly opened page starts fitted to the board (once per page: later
  // board resizes must not fight a zoom the user chose by hand)
  const fittedFor = useRef(0);
  useEffect(() => {
    if (!board.w || !board.h || fittedFor.current === current) return;
    fittedFor.current = current;
    fitZoom();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current, board.w, board.h]);

  function copy(text: string, what: string) {
    void navigator.clipboard?.writeText(text);
    setNote(`${what}를 복사했습니다.`);
  }

  async function refit(targets: number[]) {
    if (!targets.length) return;
    setCompiling(true);
    setError(null);
    setNote(null);
    try {
      // Re-run the layout stage for these pages, then read the page back.
      // The prompt is compiled live from the conti + fitted layout, so it
      // follows without a separate prompt stage.
      await api.runStage({
        slug,
        stage: "manga-5-layout",
        episode: ep,
        dry: false,
        pages: targets,
      });
      const fresh = await Promise.allSettled(targets.map((p) => api.pagePreview(slug, ep, p, lang, tier)));
      setCache((c) => {
        const next = { ...c };
        fresh.forEach((r, i) => {
          if (r.status === "fulfilled") next[targets[i]] = r.value;
        });
        return next;
      });
      setNote(targets.length === 1 ? `${targets[0]}페이지 레이아웃을 다시 맞췄습니다.` : `${targets.length}페이지 레이아웃을 다시 맞췄습니다.`);
      onChanged?.();
    } catch (e) {
      setError(String(e));
    } finally {
      setCompiling(false);
    }
  }

  const all = Array.from({ length: total }, (_, i) => i + 1);

  return (
    <div className="prompt-editor">
      {/* ----------------------------------------------------------- pages */}
      <aside className="prompt-pages" aria-label="페이지 목록">
        <div className="prompt-pages-head">
          <strong>페이지</strong>
          <span className="muted">{total}</span>
        </div>
        {verifyProblem && (
          <div
            role="alert"
            style={{
              margin: "6px 8px",
              padding: "6px 8px",
              border: "1px solid var(--danger)",
              borderRadius: 6,
              color: "var(--danger)",
              fontSize: 12,
            }}
          >
            검증 실패 — {verifyProblem}
          </div>
        )}
        {verifyCounts[0] && (
          <div style={{ margin: "4px 8px", fontSize: 12, color: "var(--fg-muted)" }}>
            페이지 미지정: ●{verifyCounts[0].errors} ▲{verifyCounts[0].warnings} ?{verifyCounts[0].unchecked}
          </div>
        )}
        {all.map((p) => {
          const d = cache[p];
          const bad = failed[p];
          return (
            <button
              key={p}
              className={`prompt-page${p === current ? " is-current" : ""}${bad ? " is-empty" : ""}`}
              onClick={() => setCurrent(p)}
              aria-current={p === current}
              title={bad ? `프롬프트 없음 — ${bad}` : d ? d.layout?.template_id : "불러오는 중"}
            >
              <PageThumb page={d} />
              {/* the words sit under the drawing, never in place of it */}
              <span className="prompt-page-info">
                <span className="prompt-page-n">
                  {String(p).padStart(2, "0")}
                  {verifyCounts[p] ? (
                    <span style={{ marginLeft: 4, fontSize: 11, fontFamily: "var(--font-mono)" }}>
                      {verifyCounts[p].errors > 0 && (
                        <span style={{ color: "var(--danger)" }} title="오류">
                          ●{verifyCounts[p].errors}
                        </span>
                      )}
                      {verifyCounts[p].warnings > 0 && (
                        <span style={{ color: "#b7791f", marginLeft: 3 }} title="경고">
                          ▲{verifyCounts[p].warnings}
                        </span>
                      )}
                      {verifyCounts[p].unchecked > 0 && (
                        <span style={{ color: "var(--fg-muted)", marginLeft: 3 }} title="미검사">
                          ?{verifyCounts[p].unchecked}
                        </span>
                      )}
                    </span>
                  ) : null}
                </span>
                <span className="prompt-page-meta">
                  {d ? (
                    <>
                      <span>{d.panel_count}컷</span>
                      <span className="muted">글자 {d.preview.text_count}</span>
                    </>
                  ) : bad ? (
                    <span className="muted">비어 있음</span>
                  ) : (
                    <span className="muted">…</span>
                  )}
                </span>
              </span>
              {d?.layout?.template_id && (() => {
                const meta = lib.get(d.layout!.template_id!);
                if (!meta) return null;
                const usage = (meta.usage ?? []).slice(0, 2).join(" · ");
                const freq = meta.frequency && meta.frequency !== "Standard"
                  ? ` · ${meta.frequency}` : "";
                return (
                  <span className="prompt-page-attr" title={meta.name}>
                    {usage}{freq}
                  </span>
                );
              })()}
            </button>
          );
        })}
      </aside>

      {/* ------------------------------------------------------------ page */}
      <section className="prompt-canvas" aria-label="선택한 페이지">
        <div className="prompt-canvas-head">
          <div className="prompt-canvas-title">
            <span className="line">
              <strong>
                {current} / {total}
              </strong>
              {data?.layout?.template_id && (
                <span className="mono">{data.layout.template_id}</span>
              )}
              {data?.page_type && <span className="chip">{data.page_type}</span>}
              {verifyCounts[current] &&
                (verifyCounts[current].errors > 0 ||
                  verifyCounts[current].warnings > 0 ||
                  verifyCounts[current].unchecked > 0) && (
                  <span className="verify-badges">
                    {verifyCounts[current].errors > 0 && (
                      <span className="vbadge vbadge--err" title={`이 페이지 오류 ${verifyCounts[current].errors}`}>
                        ●{verifyCounts[current].errors}
                      </span>
                    )}
                    {verifyCounts[current].warnings > 0 && (
                      <span className="vbadge vbadge--warn" title={`이 페이지 경고 ${verifyCounts[current].warnings}`}>
                        ▲{verifyCounts[current].warnings}
                      </span>
                    )}
                    {verifyCounts[current].unchecked > 0 && (
                      <span className="vbadge" title={`이 페이지 미검사 ${verifyCounts[current].unchecked}`}>
                        ?{verifyCounts[current].unchecked}
                      </span>
                    )}
                  </span>
                )}
              {verifyTotals && (verifyTotals.errors > 0 || verifyTotals.warnings > 0) && (
                <span
                  className={`verify-total ${verifyTotals.errors > 0 ? "is-bad" : "is-warn"}`}
                  title="에피소드 전체 검사 결과"
                >
                  검사 ●{verifyTotals.errors} ▲{verifyTotals.warnings}
                </span>
              )}
            </span>
            {data && (data.layout_meta?.name || data.layout_meta?.usage?.length) && (
              <span
                className="sub"
                title={[
                  data.layout_meta?.name,
                  (data.layout_meta?.usage ?? []).join(" · "),
                  data.layout_meta?.frequency,
                ].filter(Boolean).join(" · ")}
              >
                {data.layout_meta?.name}
                {data.layout_meta?.usage?.length
                  ? ` · ${data.layout_meta.usage.join(" · ")}`
                  : ""}
                {data.layout_meta?.frequency
                  ? ` · ${data.layout_meta.frequency}`
                  : ""}
              </span>
            )}
          </div>
          <div className="prompt-canvas-tools">
            <button className="btn" style={{ minHeight: 28, minWidth: 30 }} onClick={() => zoomAt(1 / 1.2)} title="축소">−</button>
            <span className="muted" style={{ fontSize: "var(--text-sm)", minWidth: 44, textAlign: "center", fontFamily: "var(--font-mono)" }}>
              {Math.round(zoom * 100)}%
            </span>
            <button className="btn" style={{ minHeight: 28, minWidth: 30 }} onClick={() => zoomAt(1.2)} title="확대">+</button>
            <button className="btn" style={{ minHeight: 28 }} onClick={fitZoom} title="화면에 맞춤">맞춤</button>
            {(
              [
                ["borders", "테두리"],
                ["lettering", "글자"],
                ["captions", "설명"],
                ["figures", "실루엣"],
                ["grid", "눈금"],
                ["hex", "헥스맵"],
                ["order", "읽기 순서"],
                ["colorcode", "색 구분"],
              ] as const
            ).map(([k, label]) => (
              <button key={k} className="btn toggle" aria-pressed={show[k]} style={{ minHeight: 28 }} onClick={() => setShow({ ...show, [k]: !show[k] })}>
                {label}
              </button>
            ))}
          </div>
        </div>

        {model ? (
          <div
            ref={setCanvas}
            className={`prompt-zoom${dragging ? " is-dragging" : ""}`}
            aria-label="페이지 확대 영역"
            onPointerDown={(e) => {
              // the whole page is a draggable sheet; a press that never moves
              // stays a click on the shape under it
              drag.current = { x: e.clientX, y: e.clientY, panX: pan.x, panY: pan.y, moved: false };
            }}
            onPointerMove={(e) => {
              const el = canvasRef.current;
              const d = drag.current;
              if (!el || !d) return;
              const dx = e.clientX - d.x;
              const dy = e.clientY - d.y;
              if (!d.moved) {
                if (Math.abs(dx) + Math.abs(dy) < 5) return;
                d.moved = true;
                el.setPointerCapture?.(e.pointerId);
                setDragging(true);
              }
              setPan({ x: d.panX + dx, y: d.panY + dy });
            }}
            onPointerUp={(e) => {
              const el = canvasRef.current;
              if (el?.hasPointerCapture?.(e.pointerId)) el.releasePointerCapture(e.pointerId);
              drag.current = null;
              setDragging(false);
            }}
            onPointerCancel={(e) => {
              const el = canvasRef.current;
              if (el?.hasPointerCapture?.(e.pointerId)) el.releasePointerCapture(e.pointerId);
              drag.current = null;
              setDragging(false);
            }}
          >
            <div
              className="prompt-world"
              style={{ transform: `translate(${pan.x}px, ${pan.y}px)` }}
            >
              <div
                ref={pageRef}
                style={{ width: zoom * (board.w || 600) * 0.8, minWidth: 1, flex: "0 0 auto", position: "relative" }}
              >
                <ManuscriptPreview
                  model={model}
                  showBorders={show.borders}
                  showLettering={show.lettering}
                  showCaptions={show.captions}
                  showGrid={show.grid}
                  showHex={show.hex}
                  showFigures={show.figures}
                  showOrder={show.order}
                  colorCode={show.colorcode}
                  badRefs={verifyCounts[current]?.texts ?? []}
                  badCuts={verifyCounts[current]?.cuts ?? []}
                  reading={data?.reading ?? data?.layout?.reading}
                  maxHeight="none"
                />
              </div>
            </div>
          </div>
        ) : (
          <EmptyState
            title={loading ? "불러오는 중…" : pageFailed ? "이 페이지에는 프롬프트가 없습니다" : "페이지 없음"}
            hint={
              pageFailed
                ? "오른쪽의 '이 페이지 프롬프트 다시 만들기'로 만들 수 있습니다."
                : "왼쪽에서 페이지를 선택하세요."
            }
          />
        )}
      </section>

      {/* ------------------------------------------------------------ side */}
      <aside className="prompt-side" aria-label="페이지 설정과 프롬프트">
        <div className="card stack-tight">
          <div className="row" style={{ gap: "var(--s-2)", flexWrap: "wrap", alignItems: "center" }}>
            <span className="muted" style={{ fontSize: "var(--text-sm)" }}>언어</span>
            {LANGS.map((l) => (
              <button key={l.id} className="btn toggle" aria-pressed={lang === l.id} onClick={() => onLang(l.id)}>
                {l.label}
              </button>
            ))}
          </div>
          <div className="row" style={{ gap: "var(--s-2)", flexWrap: "wrap", alignItems: "center" }}>
            <span className="muted" style={{ fontSize: "var(--text-sm)" }}>해상도</span>
            <TierPicker value={tier} onChange={onTier} />
          </div>
          <div className="row" style={{ gap: "var(--s-2)", flexWrap: "wrap" }}>
            <button className="btn" disabled={!data} onClick={() => data && copy(data.prompt, "프롬프트")}>
              프롬프트 복사
            </button>
            <button className="btn" disabled={!data?.negative} onClick={() => data?.negative && copy(data.negative, "네거티브")}>
              네거티브 복사
            </button>
          </div>
          {note && <Note tone="ok">{note}</Note>}
          {error && <Note tone="bad">{error}</Note>}
        </div>

        <div className="card stack-tight">
          <strong style={{ fontSize: "var(--text-sm)" }}>레이아웃 다시 맞추기</strong>
          <div className="row" style={{ gap: "var(--s-2)", flexWrap: "wrap" }}>
            <button className="btn btn--primary" disabled={compiling} onClick={() => void refit([current])}>
              {compiling ? "맞추는 중…" : `${current}페이지`}
            </button>
            <button className="btn" disabled={compiling} onClick={() => void refit(all)}>
              전체 {total}페이지
            </button>
          </div>
          <span className="muted" style={{ fontSize: "var(--text-sm)" }}>
            콘티의 모양에 맞춰 칸막이를 다시 고릅니다. 프롬프트는 그 결과에서 바로 다시 컴파일됩니다.
          </span>
        </div>

        <div className="card stack-tight">
          <strong style={{ fontSize: "var(--text-sm)" }}>컷의 성격</strong>
          {data?.panels?.length ? (
            data.panels.map((m) => (
              <div key={m.n} className="cut-row">
                <span className="cut-row-n">{m.n}</span>
                <div className="row" style={{ gap: "var(--s-1)", flexWrap: "wrap", marginRight: "auto" }}>
                  {m.purposes.map((t) => (
                    <span key={t} className={`chip cut-chip cut-chip--${t}`} title={PURPOSE[t]?.hint ?? t}>
                      {PURPOSE[t]?.label ?? t}
                    </span>
                  ))}
                  {m.characters.map((c) => (
                    <span key={c} className="chip" title="이 컷에 등장하는 인물">
                      {c}
                    </span>
                  ))}
                </div>
                <span className="muted cut-row-shot">{m.shot ?? ""}</span>
              </div>
            ))
          ) : (
            <span className="muted" style={{ fontSize: "var(--text-sm)" }}>이 페이지의 콘티가 없습니다.</span>
          )}
        </div>

        <details className="card">
          <summary style={{ cursor: "pointer", fontSize: "var(--text-sm)", fontWeight: 600 }}>프롬프트 원문</summary>
          <pre className="rules-pre prompt-pre" style={{ maxHeight: 320 }}>{data?.prompt ?? "없음"}</pre>
        </details>

        <details className="card">
          <summary style={{ cursor: "pointer", fontSize: "var(--text-sm)", fontWeight: 600 }}>네거티브</summary>
          <pre className="rules-pre" style={{ whiteSpace: "pre-wrap", maxHeight: 240 }}>{data?.negative ?? "없음"}</pre>
        </details>
      </aside>
    </div>
  );
}
