import { useEffect, useState } from "react";
import { api, type Lang, type ProjectSummary, type StageStatus } from "../api";
import StageRunner, { STAGE_LABEL } from "../components/StageRunner";
import StageReview from "../components/StageReview";
import { Note } from "../components/ui";
import { SCOPE_LABEL, stepMeta, stepsFor, stageState } from "../lib/steps";
import { actorLabel } from "../lib/live";
import { episodeSummary, hasEpisode, openEpisodeId } from "../lib/project";
import StepMode from "./steps/StepMode";
import StepStory from "./steps/StepStory";
import StepSettings from "./steps/StepSettings";
import ProductionBoard from "../components/ProductionBoard";
import PromptEditor from "./PromptEditor";
import ComicPrompts from "./ComicPrompts";

/**
 * The step screen.
 *
 * One step at a time, chosen from the production board. Steps 1-2 are forms;
 * 3-5 are pipeline stages. Conti-first: the conti authors the cuts, the page
 * plan is derived from it, and the layout fits the conti's shapes. The layout
 * step is also the page view: the fitted panel boxes, the reading order and
 * the compiled prompt, one page at a time.
 */

const STAGE_STEP: Record<string, number> = {
  "manga-1-source": 1,
  "comic-1-brief": 1,
  "manga-3-bible": 3,
  "manga-4-conti": 4,
  "comic-5-plan": 4,
  // the derived page plan belongs to the conti screen, not a step of its own
  "manga-6-page-plan": 4,
  "comic-6-scene": 5,
  "manga-5-layout": 5,
  "comic-7-prompts": 6,
};

function readWizardUrl() {
  const q = new URLSearchParams(window.location.search);
  const page = Number(q.get("page"));
  const block = Number(q.get("block"));
  const tier = q.get("tier");
  return {
    ep: q.get("ep"),
    page: Number.isFinite(page) && page >= 1 ? Math.floor(page) : 1,
    block: Number.isFinite(block) && block >= 1 ? Math.floor(block) : 1,
    tier: tier === "S" || tier === "M" || tier === "L" || tier === "XL" ? tier : "M",
  };
}

export default function Wizard({
  lang,
  slug,
  step,
  onSlug,
  onStep,
  onLang,
  onChanged,
  follow,
  live,
  liveTick,
}: {
  lang: Lang;
  slug: string | null;
  step: number;
  onSlug: (slug: string | null) => void;
  onStep: (n: number) => void;
  onLang: (lang: Lang) => void;
  onChanged?: () => void;
  // the page the pipeline is working on, from the live feed. A stage run is
  // minutes long and touches one page at a time, so the screen follows the work
  // instead of leaving you to find it.
  follow?: { page: number; nonce: number } | null;
  live?: {
    stage: string;
    episode?: string | null;
    block?: number;
    index?: number;
    total?: number;
    label?: string;
    page?: number;
    actor?: string;
    since?: number;
    nonce?: number;
  } | null;
  liveTick?: number;
}) {
  const init = readWizardUrl();
  const [project, setProject] = useState<ProjectSummary | null>(null);
  const [stages, setStages] = useState<StageStatus[]>([]);
  const [ep, setEp] = useState<string | null>(init.ep);
  const [page, setPage] = useState(init.page);
  const [block, setBlock] = useState(init.block);
  const [tier, setTier] = useState(init.tier);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [followLive, setFollowLive] = useState(true);

  // manga has five steps (the derived page plan shares the conti screen);
  // comic has six. Both the last step and the page editor therefore depend on
  // the mode, never on a hard-coded number.
  const mode = project?.mode ?? "manga";
  const maxStep = Math.max(...stepsFor(mode).map((s) => s.n));
  // the page view is the last step: the layout page for manga, the prompt
  // page for comic. Both are the place a page is inspected one at a time.
  const editorStep = mode === "comic" ? 6 : 5;

  useEffect(() => {
    onSlug(slug);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug]);

  // Follow the work. The nonce is what makes this an event rather than a value:
  // the same page can be rewritten twice in a row, and the second rewrite is
  // still worth moving to.
  useEffect(() => {
    if (follow && follow.page >= 1) setPage(follow.page);
  }, [follow?.nonce, follow?.page]);

  // Follow the pipeline itself: an agent's stage run advances the screen to the
  // step it is working on, the block it is on and the page it just wrote. The
  // user can turn this off and browse while the work continues in the background.
  useEffect(() => {
    if (!followLive || !live) return;
    const target = STAGE_STEP[live.stage];
    if (target && target !== step) onStep(target);
    if (live.episode && live.episode !== ep) setEp(live.episode);
    if (typeof live.block === "number" && live.block > 0 && live.block !== block) setBlock(live.block);
    if (typeof live.page === "number" && live.page > 0 && live.page !== page) setPage(live.page);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live?.stage, live?.episode, live?.block, live?.index, live?.page, followLive]);

  useEffect(() => {
    if (!slug) {
      setProject(null);
      setStages([]);
      setEp(null);
      return;
    }
    let alive = true;
    api
      .projects()
      .then((all) => {
        if (!alive) return;
        setProject(all.find((x) => x.slug === slug) ?? null);
      })
      .catch((e) => alive && setError(String(e)));
    return () => {
      alive = false;
    };
  }, [slug, step, liveTick]);

  useEffect(() => {
    if (!slug || !ep) {
      setStages([]);
      return;
    }
    api
      .stages(slug, ep)
      .then(setStages)
      .catch(() => setStages([]));
  }, [slug, ep, step, liveTick]);

  useEffect(() => {
    if (!project) return;
    if (!hasEpisode(project, ep)) setEp(openEpisodeId(project));
  }, [project, ep]);

  useEffect(() => {
    if (!slug || !project) return;
    // legacy URLs still carry the old step numbers (page plan at 6, prompts at 8)
    if (step > maxStep) onStep(maxStep);
  }, [slug, project, step, onStep, maxStep]);

  useEffect(() => {
    const fromUrl = new URLSearchParams(window.location.search).get("tier");
    if (fromUrl) return;
    if (project?.canvas?.tier) setTier(project.canvas.tier);
  }, [project?.canvas?.tier]);

  useEffect(() => {
    if (!slug) return;
    const q = new URLSearchParams(window.location.search);
    if (ep) q.set("ep", ep); else q.delete("ep");
    if (step === editorStep) q.set("page", String(Math.max(1, page))); else q.delete("page");
    if (step >= 3 && step <= maxStep) q.set("block", String(Math.max(1, block))); else q.delete("block");
    if (step === editorStep) q.set("tier", tier); else q.delete("tier");
    const next = `${window.location.pathname}${q.toString() ? `?${q.toString()}` : ""}${window.location.hash}`;
    const cur = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (next !== cur) window.history.replaceState(null, "", next);
  }, [slug, step, ep, page, block, tier, editorStep, maxStep]);

  const episode = episodeSummary(project, ep);
  const pageTotal = episode?.page_total ?? null;
  const pages = Math.max(1, pageTotal ?? 1);
  const blocks = Math.max(1, Math.ceil(pages / 4));

  function refresh() {
    setError(null);
    setNote(null);
    if (!slug) return;
    api.projects().then((all) => setProject(all.find((x) => x.slug === slug) ?? null)).catch((e) => setError(String(e)));
    if (ep) api.stages(slug, ep).then(setStages).catch(() => {});
    // the shell's board and header also read the disk — tell them it changed
    onChanged?.();
  }

  async function createProject(body: Parameters<typeof api.createProject>[0]) {
    setBusy(true);
    setError(null);
    try {
      const created = await api.createProject(body);
      onSlug(created.slug);
      setNote(`프로젝트 ${created.slug} 를 만들었습니다. 이제 1단계에서 스토리를 넣으세요.`);
      onStep(1);
      return created.slug;
    } catch (e) {
      setError(String(e));
      return "";
    } finally {
      setBusy(false);
    }
  }

  async function patchProject(patch: Record<string, unknown>) {
    if (!slug) return;
    setBusy(true);
    setError(null);
    try {
      await api.patchProject(slug, patch);
      setNote("저장했습니다.");
      refresh();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  const meta = stepMeta(step, mode);
  const headState: { text: string; cls: string } | null = (() => {
    if (!slug || !project) return { text: "현재 결과 없음", cls: "" };
    const stageId = meta?.stages?.[0];
    if (step === 2) return { text: "설정됨", cls: "chip--ok" };
    if (!stageId) return null;
    const st = stages.find((s) => s.id === stageId);
    if (!st) return { text: "현재 결과 없음", cls: "" };
    const s = stageState(st.state);
    if (s === "done") return { text: "현재 결과 있음", cls: "chip--ok" };
    if (s === "stale") return { text: "변경됨 — 다시 만들기", cls: "chip--warn" };
    if (s === "waiting") return { text: "먼저 필요한 단계", cls: "chip--warn" };
    if (s === "ready") return { text: "현재 결과 없음", cls: "" };
    return { text: st.reason ?? "이 프로젝트에는 없음", cls: "" };
  })();

  function renderStage(stageId: string, extra?: { onPickCut?: (p: number) => void }) {
    const st = stages.find((s) => s.id === stageId);
    if (st && stageState(st.state) === "skip") {
      return (
        <div className="card stack-tight">
          <strong>{stageId}</strong>
          <span className="muted" style={{ fontSize: "var(--text-sm)" }}>{st.reason}</span>
        </div>
      );
    }
    return (
        <StageRunner
          key={stageId}
          slug={slug!}
          ep={ep}
          stage={stageId}
          block={block}
          blocks={blocks}
          onBlock={setBlock}
          episodePages={(project as any)?.episode_pages ?? 12}
          onRan={refresh}
          refreshToken={liveTick}
          onPickCut={extra?.onPickCut ?? ((p) => { setPage(p); onStep(editorStep); })}
        />
    );
  }

  return (
    <div className={`wrap${slug && project ? " wrap--wide" : ""}`}>
      {meta && (
        <div className="step-head">
          <div className="step-title">
            {meta.n} · {meta.label}
            <span className="chip">{SCOPE_LABEL[meta.scope]}</span>
            {headState && <span className={"chip " + headState.cls}>{headState.text}</span>}
            {slug && (
              <ProductionBoard
                compact
                slug={slug}
                mode={mode}
                stages={stages}
                current={step}
                onPick={(n) => onStep(n)}
              />
            )}
          </div>
        </div>
      )}

      {error && <Note tone="bad">{error}</Note>}
      {note && <Note tone="ok">{note}</Note>}

      {live && (
        <div className="card stack-tight" style={{ borderColor: "var(--primary)" }}>
          <div className="row" style={{ alignItems: "center", gap: "var(--s-2)", flexWrap: "wrap" }}>
            <span className="chip chip--ok">● {actorLabel(live.actor)} 작업 중</span>
            <strong style={{ fontSize: "var(--text-sm)" }}>
              {STAGE_LABEL[live.stage] ?? live.stage}
            </strong>
            {live.label && (
              <span className="muted" style={{ fontSize: "var(--text-sm)" }}>
                {live.label}
                {live.index && live.total ? ` (${live.index}/${live.total})` : ""}
              </span>
            )}
            <button
              type="button"
              className="btn"
              style={{ marginLeft: "auto", minHeight: 28 }}
              onClick={() => setFollowLive((v) => !v)}
            >
              {followLive ? "따라가는 중 · 끄기" : "따라가기"}
            </button>
          </div>
          <div style={{ height: 6, background: "var(--surface-2, #e5e7eb)", borderRadius: 3, overflow: "hidden" }}>
            <div
              style={{
                height: "100%",
                width: `${live.total ? Math.round((100 * (live.index ?? 0)) / live.total) : 35}%`,
                background: "var(--primary)",
                transition: "width 300ms ease",
              }}
            />
          </div>
        </div>
      )}

      {(!slug || !project) && (
        <StepMode
          project={null}
          busy={busy}
          error={error}
          note={note}
          onCreate={createProject}
          onSave={patchProject}
        />
      )}

      {slug && project && step === 1 && (
        <StepStory
          slug={slug}
          project={project}
          ep={ep}
          onEp={setEp}
          onCreated={refresh}
          onStep={onStep}
          busy={busy}
          error={error}
          note={note}
        />
      )}

      {slug && project && step === 2 && (
        <StepSettings
          slug={slug}
          project={project}
          onSaved={refresh}
          busy={busy}
          error={error}
          note={note}
        />
      )}

      {slug && project && step === 3 && renderStage("manga-3-bible")}

      {slug && project && step === 4 && (mode === "comic"
        ? renderStage("comic-5-plan")
        : (
          <>
            {renderStage("manga-4-conti")}
            {/* the page plan is derived from the contis, so it is part of this
                screen: no second menu, no second run button, no approval click */}
            <div className="card stack-tight" style={{ marginTop: "var(--s-4)" }}>
              <div className="row" style={{ alignItems: "center", gap: "var(--s-2)", flexWrap: "wrap" }}>
                <strong>페이지 계획</strong>
                <span className="chip chip--ok">콘티에서 자동 파생</span>
                <span className="muted" style={{ fontSize: "var(--text-sm)" }}>
                  콘티를 저장할 때마다 자동으로 다시 계산됩니다 — 따로 실행하거나 승인하는 단계가 아닙니다.
                </span>
              </div>
              <StageReview
                slug={slug}
                ep={ep}
                stage="manga-6-page-plan"
                block={block}
                refreshToken={liveTick}
                onRan={refresh}
              />
            </div>
          </>
        ))}

      {slug && project && step === 5 && (mode === "comic"
        ? renderStage("comic-6-scene")
        : (
          /* the layout page: the fitted panel boxes, reading order and the
             compiled prompt, one page at a time. The page list on the left is
             the whole episode, so there is no second list above it. */
          <PromptEditor
            slug={slug}
            ep={ep ?? ""}
            pages={pages}
            lang={lang}
            onLang={onLang}
            tier={tier}
            onTier={setTier}
            onChanged={refresh}
            follow={follow}
          />
        ))}

      {slug && project && step === 6 && mode === "comic" && (
        <ComicPrompts slug={slug} ep={ep ?? ""} pages={pages} lang={lang} onLang={onLang} tier={project.canvas?.tier ?? "M"} />
      )}
    </div>
  );
}
