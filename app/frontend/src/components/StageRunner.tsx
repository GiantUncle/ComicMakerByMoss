import { useEffect, useState, useSyncExternalStore } from "react";
import { api, type StageStatus } from "../api";
import StageReview from "./StageReview";
import { IssueList, Note } from "./ui";
import { STATE_LABEL, stageState } from "../lib/steps";
import { getRun, runKey, setRun, subscribeRun } from "../lib/runState";

/**
 * One stage, runnable.
 *
 * The step screen for any of the model stages: a sticky top bar with the
 * current state and the one primary action, then the current artifact below
 * it. Block stages (conti, layout) work four pages at a time, so they carry a
 * block stepper in the top bar.
 */

export const STAGE_LABEL: Record<string, string> = {
  "manga-1-source": "스토리",
  "manga-2-project": "프로젝트 설정",
  "manga-3-bible": "캐스트",
  "manga-4-refsheets": "레퍼런스 시트",
  "manga-5-conti": "콘티 — 페이지 분할 · 컷 · 모양 · 대사 (KO/EN/JA)",
  "manga-6-page-plan": "페이지 계획 — 콘티에서 파생",
  "manga-7-layout": "레이아웃 — 콘티의 모양에 맞춰 칸막이",
  "manga-8-artwork": "원고 — 만화가가 페이지를 그린다",
  "manga-9-prompts": "프롬프트",
  "comic-1-brief": "브리프",
  "comic-5-plan": "순간 계획",
  "comic-6-scene": "장면 — 프레임을 그린다",
  "comic-7-prompts": "프롬프트",
};

export default function StageRunner({  slug,
  ep,
  stage,
  block,
  blocks,
  onBlock,
  episodePages,
  onRan,
  refreshToken,
  onPickCut,
}: {
  slug: string;
  ep: string | null;
  stage: string;
  block: number;
  blocks: number;
  onBlock: (b: number) => void;
  episodePages?: number;
  onRan?: () => void;
  refreshToken?: number;
  onPickCut?: (page: number) => void;
}) {
  const [status, setStatus] = useState<StageStatus | null>(null);
  const [selectedPages, setSelectedPages] = useState<number[]>([]);
  const [feedback, setFeedback] = useState("");
  const [planPages, setPlanPages] = useState<number>(episodePages ?? 12);
  const [promptOpen, setPromptOpen] = useState(false);
  const [promptBusy, setPromptBusy] = useState(false);
  const [promptData, setPromptData] = useState<{ system: string; user: string } | null>(null);
  const [promptError, setPromptError] = useState<string | null>(null);
  const [reviewTick, setReviewTick] = useState(0);
  // the model's answer, pasted by the person: there is no external LLM API, so a
  // model stage runs either from an agent (MCP) or from a reply typed here
  const [replyText, setReplyText] = useState("");
  const [replyBusy, setReplyBusy] = useState(false);
  type BatchItem = { block: number; pages: string; ok: boolean; note?: string; error?: string };
  const [batch, setBatch] = useState<{ running: boolean; mode: "run" | "retake"; current: number; total: number; items: BatchItem[] } | null>(null);

  const perBlock = stage === "manga-5-conti" || stage === "manga-7-layout" || stage === "manga-8-artwork" || stage === "manga-9-prompts" || stage === "comic-6-scene" || stage === "comic-7-prompts";
  const pageScoped = stage === "manga-5-conti" || stage === "comic-5-plan" || perBlock;
  // the episode page count belongs to the conti: it splits the story into pages
  const isPlan = stage === "manga-5-conti" || stage === "comic-5-plan";
  const isModelStage = stage === "manga-1-source" || stage === "manga-3-bible" || stage === "manga-5-conti" || stage === "manga-8-artwork" || stage === "comic-1-brief" || stage === "comic-5-plan" || stage === "comic-6-scene";
  const rkey = runKey(slug, ep, stage, perBlock ? block : 1);
  const runState = useSyncExternalStore(subscribeRun, () => getRun(rkey), () => getRun(rkey));
  const { busy: runBusy, result, error } = runState;
  const busy = runBusy || !!batch?.running;

  useEffect(() => {
    setPlanPages(episodePages ?? 12);
  }, [episodePages, slug, stage]);

  const reload = () => {
    api
      .stages(slug, ep)
      .then((rows) => setStatus(rows.find((r) => r.id === stage) ?? null))
      .catch(() => setStatus(null));
    api
  };

  useEffect(() => {
    const key = runKey(slug, ep, stage, perBlock ? block : 1);
    if (!getRun(key).busy) setRun(key, { result: null, dry: null, error: null });
    setSelectedPages([]);
    setFeedback("");
    reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug, ep, stage, block]);

  // a live write from an agent is a refresh of this stage's current artifact
  useEffect(() => {
    if (refreshToken) {
      reload();
      setReviewTick((t) => t + 1);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshToken]);

  async function fetchPrompt() {
    setPromptBusy(true);
    setPromptError(null);
    setPromptData(null);
    setPromptOpen(true);
    try {
      const r = await api.runStage({
        slug,
        stage,
        episode: ep,
        block: perBlock ? block : 1,
        dry: true,
        ...(isPlan ? { episode_pages: planPages } : {}),
        ...(stage === "manga-8-artwork" && selectedPages.length === 1 ? { pages: selectedPages } : {}),
      });
      setPromptData({
        system: String((r as unknown as { system?: string }).system ?? ""),
        user: String((r as unknown as { user?: string })?.user ?? ""),
      });
    } catch (e) {
      setPromptError(String(e));
    } finally {
      setPromptBusy(false);
    }
  }

  function blockRange(b: number) {
    return `${(b - 1) * 4 + 1}–${b * 4}p`;
  }

  // conti-first chain: the page plan is derived inside the conti run itself,
  // so only the layout has to follow the last block.
  async function afterConti(b: number) {
    if (b < blocks) return;
    for (let k = 1; k <= Math.max(1, blocks); k++) {
      await api.runStage({ slug, stage: "manga-7-layout", episode: ep, block: k, dry: false });
    }
  }

  async function run(dryRun: boolean) {
    if (dryRun) {
      await fetchPrompt();
      return;
    }
    // a model stage has no model to call: the reply comes from an agent over
    // MCP, or from a person pasting one in the prompt dialog
    if (isModelStage) {
      await fetchPrompt();
      return;
    }
    if (perBlock && blocks > 1) {
      await runAllBlocks("run");
      return;
    }
    setRun(rkey, { busy: true, error: null });
    try {
      const r = await api.runStage({
        slug,
        stage,
        episode: ep,
        block: perBlock ? block : 1,
        dry: false,
        ...(isPlan ? { episode_pages: planPages } : {}),
      });
      if (stage === "manga-5-conti") {
        const b = perBlock ? block : 1;
        await afterConti(b);
      } else if (stage === "comic-6-scene") {
        const b = perBlock ? block : 1;
        await api.runStage({ slug, stage: "comic-7-prompts", episode: ep, block: b, dry: false });
      }
      setRun(rkey, { busy: false, result: r, dry: null });
      reload();
      setReviewTick((t) => t + 1);
      onRan?.();
    } catch (e) {
      setRun(rkey, { busy: false, error: String(e) });
    }
  }

  async function submitReply() {
    if (stage === "manga-8-artwork" && selectedPages.length !== 1) {
      setPromptError("8단계(원고)는 페이지 카드에서 페이지를 하나만 선택하세요.");
      return;
    }
    setReplyBusy(true);
    setPromptError(null);
    try {
      const r = await api.runStage({
        slug,
        stage,
        episode: ep,
        block: perBlock ? block : 1,
        dry: false,
        ...(isPlan ? { episode_pages: planPages } : {}),
        ...(stage === "manga-8-artwork" ? { pages: selectedPages } : {}),
        ...(feedback.trim() ? { feedback: feedback.trim() } : {}),
        ...(replyText.trim() ? { reply: replyText } : {}),
      });
      setRun(rkey, { busy: false, result: r, dry: null });
      setReplyText("");
      setPromptOpen(false);
      reload();
      setReviewTick((t) => t + 1);
      onRan?.();
    } catch (e) {
      setPromptError(String(e));
    } finally {
      setReplyBusy(false);
    }
  }

  async function runAllBlocks(mode: "run" | "retake") {
    const total = Math.max(1, blocks);
    const items: BatchItem[] = [];
    setBatch({ running: true, mode, current: 1, total, items: [] });
    const fb = feedback.trim() || (mode === "retake" ? "전체 다시 실행" : "실행");
    try {
      for (let b = 1; b <= total; b++) {
        // record each block under ITS OWN run key: the block prop advances
        // mid-loop via onBlock, so the start-block key would hide a later
        // block's error/result from the screen that goes looking for it.
        const bkey = runKey(slug, ep, stage, b);
        setRun(bkey, { error: null, result: null });
        setBatch({ running: true, mode, current: b, total, items: [...items] });
        onBlock(b);
        try {
          if (mode === "retake") {
            await api.retakeStage({ slug, stage, episode: ep, block: b, feedback: fb });
          } else {
            await api.runStage({ slug, stage, episode: ep, block: b, dry: false });
          }
          // the derived plan, layout, artwork and prompts follow the conti
          // in the same step; do not make the user run them separately.
          if (stage === "manga-5-conti") {
            await afterConti(b);
          } else if (stage === "comic-6-scene") {
            await api.runStage({ slug, stage: "comic-7-prompts", episode: ep, block: b, dry: false });
          }
          items.push({ block: b, pages: blockRange(b), ok: true, note: stage === "manga-5-conti" ? "완료 (콘티+계획+레이아웃+원고+프롬프트)" : stage === "comic-6-scene" ? "완료 (장면+프롬프트)" : "완료" });
        } catch (e) {
          items.push({ block: b, pages: blockRange(b), ok: false, error: String(e) });
          setBatch({ running: false, mode, current: b, total, items: [...items] });
          setRun(bkey, { error: `블록 ${b} (${blockRange(b)}) 실패: ${String(e)}` });
          reload();
          setReviewTick((t) => t + 1);
          onRan?.();
          return;
        }
        setBatch({ running: true, mode, current: b, total, items: [...items] });
        setReviewTick((t) => t + 1);
      }
      setBatch({ running: false, mode, current: total, total, items: [...items] });
      setRun(runKey(slug, ep, stage, total), { result: { stage, note: stage === "manga-5-conti"
        ? `전체 ${total * 4}p 완료 — 콘티·페이지 계획·레이아웃까지 자동 생성`
        : `전체 ${total * 4}p 처리 완료` } as any });
      setFeedback("");
      setSelectedPages([]);
      reload();
      setReviewTick((t) => t + 1);
      onRan?.();
    } catch (e) {
      setBatch((prev) => (prev ? { ...prev, running: false } : prev));
    }
  }

  async function rerunWhole() {
    if (isModelStage) {
      await fetchPrompt();
      return;
    }
    if (perBlock && blocks > 1) {
      await runAllBlocks("retake");
      return;
    }
    setRun(rkey, { busy: true, error: null, result: null });
    try {
      const r = await api.retakeStage({
        slug,
        stage,
        episode: ep,
        block: perBlock ? block : 1,
        feedback: feedback.trim() || "전체 다시 실행",
        ...(isPlan ? { episode_pages: planPages } : {}),
      });
      if (stage === "manga-5-conti") {
        const b = perBlock ? block : 1;
        await afterConti(b);
      }
      setRun(rkey, { busy: false, result: { stage, note: r.note ?? "이 단계를 다시 실행했습니다" } });
      setFeedback("");
      setSelectedPages([]);
      reload();
      setReviewTick((t) => t + 1);
      onRan?.();
    } catch (e) {
      setRun(rkey, { busy: false, error: String(e) });
    }
  }

  async function rerunSelected() {
    if (isModelStage) {
      await fetchPrompt();
      return;
    }
    if (selectedPages.length === 0) return;
    // group by block for per-block stages
    if (perBlock) {
      const byBlock = new Map<number, number[]>();
      for (const p of selectedPages) {
        const b = Math.max(1, Math.ceil(p / 4));
        if (!byBlock.has(b)) byBlock.set(b, []);
        byBlock.get(b)!.push(p);
      }
      const blockList = Array.from(byBlock.keys()).sort((a, b) => a - b);
      const items: BatchItem[] = [];
      setBatch({ running: true, mode: "retake", current: blockList[0] ?? 1, total: blockList.length, items: [] });
      const fb = feedback.trim() || "선택 페이지 다시 실행";
      for (const b of blockList) {
        const bkey = runKey(slug, ep, stage, b);
        setRun(bkey, { error: null, result: null });
        setBatch({ running: true, mode: "retake", current: b, total: blockList.length, items: [...items] });
        onBlock(b);
        try {
          await api.retakeStage({ slug, stage, episode: ep, block: b, feedback: fb, pages: byBlock.get(b) });
          // a redrawn conti drags its plan and layout with it
          if (stage === "manga-5-conti") {
            await afterConti(b);
          } else if (stage === "comic-6-scene") {
            const sel = byBlock.get(b);
            await api.runStage({ slug, stage: "comic-7-prompts", episode: ep, block: b, dry: false, pages: sel });
          }
          items.push({ block: b, pages: (byBlock.get(b) || []).join(",") + "p", ok: true, note: "완료" });
        } catch (e) {
          items.push({ block: b, pages: (byBlock.get(b) || []).join(",") + "p", ok: false, error: String(e) });
          setBatch({ running: false, mode: "retake", current: b, total: blockList.length, items: [...items] });
          setRun(bkey, { error: `블록 ${b} 선택 페이지 실패: ${String(e)}` });
          reload(); setReviewTick((t) => t + 1); onRan?.();
          return;
        }
        setBatch({ running: true, mode: "retake", current: b, total: blockList.length, items: [...items] });
        setReviewTick((t) => t + 1);
      }
      const lastBlock = blockList[blockList.length - 1] ?? 1;
      setBatch({ running: false, mode: "retake", current: lastBlock, total: blockList.length, items: [...items] });
      setRun(runKey(slug, ep, stage, lastBlock), { result: { stage, note: `선택한 페이지 ${selectedPages.length}개 다시 실행 완료` } as any });
      setFeedback(""); setSelectedPages([]); reload(); setReviewTick((t) => t + 1); onRan?.();
      return;
    }
    setRun(rkey, { busy: true, error: null, result: null });
    try {
      const r = await api.retakeStage({
        slug,
        stage,
        episode: ep,
        block: perBlock ? block : 1,
        feedback: feedback.trim() || "선택 페이지 다시 실행",
        pages: selectedPages,
      });
      setRun(rkey, { busy: false, result: { stage, note: r.note ?? "선택한 페이지를 다시 실행했습니다" } });
      setFeedback("");
      setSelectedPages([]);
      reload();
      setReviewTick((t) => t + 1);
      onRan?.();
    } catch (e) {
      setRun(rkey, { busy: false, error: String(e) });
    }
  }

  function togglePage(p: number) {
    setSelectedPages((cur) => (cur.includes(p) ? cur.filter((x) => x !== p) : [...cur, p].sort((a, b) => a - b)));
  }
  const meta = status ? STATE_LABEL[stageState(status.state)] : null;
  const st = status ? stageState(status.state) : null;
  const validationFailed =
    (result?.issues ?? []).some((i) => i.level === "error") || !!error;
  const stateMsg =
    st === "waiting"
      ? status?.reason ?? "먼저 필요한 단계가 있습니다."
      : st === "skip"
        ? status?.reason ?? "이 프로젝트에는 없습니다."
        : st === "stale"
          ? ""                       // the chip already says it; the banner lists the pages
          : validationFailed
            ? "검증 실패 — 다시 만드세요."
            : st === "done"
              ? "현재 결과 있음 — 아래 확인"
              : "현재 결과 없음 — 만들 것 있음";

  return (
    <div className="stack" style={{ gap: "var(--s-4)" }}>
      <div className="actionbar">
        <div className="actionbar-state">
          <strong style={{ fontSize: "var(--text-lg)" }}>{STAGE_LABEL[stage] ?? stage}</strong>
          {meta && (
            <span className={`chip ${validationFailed ? "chip--bad" : meta.cls}`}>
              {validationFailed ? "검증 실패" : meta.text}
            </span>
          )}
          <span className="actionbar-msg">{stateMsg}</span>
        </div>

        <div className="row" style={{ flexWrap: "wrap", justifyContent: "flex-end", alignItems: "center" }}>
            <button
              className="btn"
              onClick={() => void fetchPrompt()}
              disabled={busy || promptBusy || (status ? stageState(status.state) === "waiting" || stageState(status.state) === "skip" : true)}
              title={isModelStage ? "이 단계에서 AI에 보내는 프롬프트를 봅니다" : "이 단계가 무엇을 하는지 미리 봅니다"}
            >
              {promptBusy ? "불러오는 중…" : isModelStage ? "AI 프롬프트 보기" : "단계 정보 보기"}
            </button>
            {pageScoped && (
              <button className="btn" onClick={rerunSelected} disabled={busy || selectedPages.length === 0} title={perBlock ? "선택한 페이지가 포함된 블록을 순서대로 다시 실행합니다" : "아래 카드에서 선택한 페이지만 다시 실행"}>
                {batch?.running && selectedPages.length > 0 ? `실행 중… ${batch.current}/${batch.total}` : `선택한 페이지만 다시${selectedPages.length > 0 ? ` (${selectedPages.length})` : ""}`}
              </button>
            )}
            {status && (stageState(status.state) === "done" || stageState(status.state) === "stale") ? (
              <button className="btn btn--primary" onClick={rerunWhole} disabled={busy} title={perBlock && blocks > 1 ? "모든 블록을 1번부터 순서대로 다시 실행합니다" : undefined}>
                {batch?.running ? `실행 중… ${batch.current}/${batch.total} (${blockRange(batch.current)})` : busy ? "실행 중…" : isModelStage ? "AI 프롬프트 · 다시 실행" : perBlock && blocks > 1 ? `전체 페이지 다시 실행` : "이 단계 다시 실행"}
              </button>
            ) : (
              <button
                className="btn btn--primary"
                onClick={() => run(false)}
                disabled={busy || (status ? stageState(status.state) !== "ready" && stageState(status.state) !== "stale" : true)}
                title={isModelStage ? "프롬프트를 열어 답변을 붙여넣고 실행합니다 (에이전트는 MCP로 직접 실행)" : perBlock && blocks > 1 ? "모든 블록을 1번부터 순서대로 실행합니다" : undefined}
              >
                {batch?.running ? `실행 중… ${batch.current}/${batch.total} (${blockRange(batch.current)})` : busy ? "실행 중…" : isModelStage ? (perBlock ? "AI 프롬프트 · 실행" : "AI 프롬프트 · 실행") : perBlock && blocks > 1 ? `전체 페이지 실행` : "이 단계 실행"}
              </button>
            )}
          </div>
          {pageScoped && (
            <div className="row" style={{ gap: "var(--s-2)", alignItems: "center", justifyContent: "flex-end", flexWrap: "wrap", width: "100%" }}>
              {isPlan && (
                <label className="row" style={{ gap: "var(--s-2)", alignItems: "center", fontSize: "var(--text-sm)", margin: 0, flex: "0 0 auto" }}>
                  <span className="muted" style={{ whiteSpace: "nowrap" }}>에피소드 페이지 수</span>
                  <input
                    type="range"
                    min={1}
                    max={32}
                    step={1}
                    value={planPages}
                    onChange={(e) => setPlanPages(Math.max(1, Math.min(32, Math.round(Number(e.target.value)))))}
                    style={{ width: 360, minWidth: 240 }}
                    aria-label="에피소드 페이지 수"
                    disabled={busy}
                  />
                  <span className="chip chip--ok" style={{ minWidth: 44, justifyContent: "center" }}>{planPages}p</span>
                </label>
              )}
              <input
                value={feedback}
                onChange={(e) => setFeedback(e.target.value)}
                placeholder="다시 실행 시 메모 (선택) — 예: 2페이지 대사 짧게"
                style={{ flex: "0 1 320px", width: 320, minWidth: 180, minHeight: 36, fontSize: "var(--text-sm)" }}
                aria-label="다시 실행 메모"
              />
              </div>
            )}
        </div>

      {status && stageState(status.state) === "stale" && (
        <Note tone="warn">
          {status.reason || "이전 단계가 변경되어 아래 결과는 낡았습니다."} 다시 실행하면 최신 결과로 교체됩니다.
        </Note>
      )}

      {batch && batch.items.length > 0 && (
        <div className="card stack-tight">
          <strong style={{ fontSize: "var(--text-sm)" }}>
            {batch.running ? `진행 중: ${batch.current}/${batch.total} (${blockRange(batch.current)})` : `처리 결과 (${batch.items.length}/${batch.total})`}
          </strong>
          <div className="rows">
            {Array.from({ length: batch.total }, (_, i) => i + 1).map((b) => {
              const it = batch.items.find((x) => x.block === b);
              const isCurrent = batch.running && batch.current === b;
              return (
                <div key={b} className={`card ${it ? (it.ok ? "chip--ok" : "chip--bad") : isCurrent ? "chip--warn" : ""}`} style={{ padding: "6px 10px", fontSize: "var(--text-sm)" }}>
                  {it ? (it.ok ? "✓" : "✕") : isCurrent ? "…" : "·"} <span className="mono">{blockRange(b)}</span> — {it ? (it.ok ? "완료" : it.error) : isCurrent ? "실행 중" : "대기"}
                </div>
              );
            })}
          </div>
        </div>
      )}
      {error && <Note tone="bad">{error}</Note>}

      {result && (
        <div className="card stack-tight">
          {result.note && <Note tone="ok">{result.note}</Note>}
          {result.warnings?.map((w, i) => (
            <Note key={i} tone="warn">
              {w}
            </Note>
          ))}
          <IssueList issues={result.issues ?? []} />
          {result.files && result.files.length > 0 && (
            <details>
              <summary className="muted" style={{ fontSize: "var(--text-sm)", cursor: "pointer" }}>
                쓴 파일 {result.files.length}개
              </summary>
              <ul className="mono" style={{ fontSize: "var(--text-sm)", margin: "var(--s-2) 0 0" }}>
                {result.files.map((f) => (
                  <li key={f}>{f}</li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}

      <StageReview
        slug={slug}
        ep={ep}
        stage={stage}
        block={block}
        refreshToken={reviewTick + (refreshToken ?? 0)}
        onRan={onRan}
        onPickCut={onPickCut}
        selectedPages={selectedPages}
        onTogglePage={pageScoped ? togglePage : undefined}
      />

      {promptOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="AI 프롬프트"
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 1000,
            background: "rgba(0,0,0,0.45)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "var(--s-4)",
          }}
          onClick={(e) => {
            if (e.target === e.currentTarget) setPromptOpen(false);
          }}
        >
          <div
            className="card"
            style={{
              width: "min(1100px, 96vw)",
              maxHeight: "88vh",
              overflow: "auto",
              display: "flex",
              flexDirection: "column",
              gap: "var(--s-3)",
            }}
          >
            <div className="row" style={{ justifyContent: "space-between", alignItems: "center", gap: "var(--s-2)" }}>
              <strong style={{ fontSize: "var(--text-lg)" }}>
                {isModelStage ? "AI 프롬프트" : "단계 정보"} — {STAGE_LABEL[stage] ?? stage}
              </strong>
              <button type="button" className="btn" onClick={() => setPromptOpen(false)}>
                닫기
              </button>
            </div>
            {promptBusy && <p className="muted">프롬프트를 불러오는 중…</p>}
            {promptError && <Note tone="bad">{promptError}</Note>}
            {promptData && (
              <div className="stack" style={{ gap: "var(--s-3)" }}>
                <div>
                  <div className="muted" style={{ fontSize: "var(--text-sm)", marginBottom: "var(--s-1)", fontWeight: 600 }}>
                    {isModelStage ? "시스템 (규칙/지시)" : "설명"}
                  </div>
                  <pre className="rules-pre" style={{ maxHeight: "32vh", overflow: "auto" }}>{promptData.system}</pre>
                </div>
                <div>
                  <div className="muted" style={{ fontSize: "var(--text-sm)", marginBottom: "var(--s-1)", fontWeight: 600 }}>
                    {isModelStage ? "사용자 (프로젝트/에피소드 자료)" : "대상/입출력"}
                  </div>
                  <pre className="rules-pre" style={{ maxHeight: "32vh", overflow: "auto" }}>{promptData.user}</pre>
                </div>
              </div>
            )}
            {isModelStage && promptData && (
              <div className="stack" style={{ gap: "var(--s-2)" }}>
                <div className="muted" style={{ fontSize: "var(--text-sm)", fontWeight: 600 }}>
                  답변 — 모델 출력(JSON 또는 텍스트)을 붙여넣으면 서버가 검증하고 파일로 저장합니다
                </div>
                <textarea
                  value={replyText}
                  onChange={(e) => setReplyText(e.target.value)}
                  rows={10}
                  placeholder={stage === "manga-1-source" ? "제공된 원고면 비워 두고 실행해도 됩니다." : "모델의 답변을 여기에 붙여넣으세요."}
                  style={{ width: "100%", fontFamily: "var(--font-mono, monospace)", fontSize: "var(--text-sm)" }}
                  disabled={replyBusy}
                />
                <div className="row" style={{ gap: "var(--s-2)", alignItems: "center" }}>
                  <span className="muted" style={{ fontSize: "var(--text-sm)", marginRight: "auto" }}>
                    {stage === "manga-8-artwork"
                      ? `원고는 한 번에 한 페이지 — 페이지 카드에서 ${selectedPages.length === 1 ? `${selectedPages[0]}p 선택됨` : "페이지 1개를 선택하세요"}.`
                      : perBlock ? `화면의 범위 기준입니다.` : "지금 화면의 범위 기준입니다."}
                  </span>
                  <button
                    className="btn btn--primary"
                    onClick={() => void submitReply()}
                    disabled={replyBusy || (!replyText.trim() && stage !== "manga-1-source")}
                  >
                    {replyBusy ? "실행 중…" : "이 답변으로 실행"}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
