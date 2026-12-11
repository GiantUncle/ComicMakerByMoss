import { useEffect, useState } from "react";
import { api, type NewEpisodeIn, type ProjectSummary } from "../../api";
import { Note } from "../../components/ui";

/**
 * Step 2 — 스토리.
 * 사용자가 붙여 넣거나 적은 내용을 보고 수정/저장하고, 필요하면 AI로 소설을 생성합니다.
 */

const ROUTES = [
  { id: "provided", label: "스토리가 있다 — 붙여넣기" },
  { id: "premise", label: "전제만 있다 — AI가 소설로 씀" },
  { id: "genre", label: "장르/분위기 — AI가 소설로 씀" },
  { id: "outline", label: "개요 — AI가 소설로 늘림" },
];

interface EpDraft {
  id: string;
  title: { ko: string; en: string; ja: string };
  route: string;
  story: string;
}

export default function StepStory({
  slug,
  project,
  ep,
  onEp,
  onCreated,
  onStep,
  busy,
  error,
  note,
}: {
  slug: string;
  project: ProjectSummary;
  ep: string | null;
  onEp: (id: string) => void;
  onCreated: (id: string) => void;
  onStep?: (n: number) => void;
  busy: boolean;
  error: string | null;
  note: string | null;
}) {
  const [text, setText] = useState("");
  const [sourceKind, setSourceKind] = useState<string | null>(null);
  const [approved, setApproved] = useState(false);
  const [adding, setAdding] = useState(false);
  const [busyLocal, setBusyLocal] = useState(false);
  const [localNote, setLocalNote] = useState<string | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const [assessment, setAssessment] = useState<any>(null);
  const [assessOpen, setAssessOpen] = useState(false);
  const [assessBusy, setAssessBusy] = useState(false);
  const [assessPrompt, setAssessPrompt] = useState<{ system: string; user: string } | null>(null);
  const [assessReply, setAssessReply] = useState("");
  const [assessError, setAssessError] = useState<string | null>(null);
  const [assessNote, setAssessNote] = useState<string | null>(null);
  const [epDraft, setEpDraft] = useState<EpDraft>({
    id: `ep${String((project?.episodes.length ?? 0) + 1).padStart(2, "0")}`,
    title: { ko: "", en: "", ja: "" },
    route: "provided",
    story: "",
  });

  const episodes = project?.episodes ?? [];
  const current = ep ?? episodes[episodes.length - 1]?.id ?? null;
  const busyAll = busy || busyLocal;
  const isComic = project?.mode === "comic";
  const briefStage = isComic ? "comic-1-brief" : "manga-1-source";

  useEffect(() => {
    if (!current) {
      setText("");
      setSourceKind(null);
      setApproved(false);
      return;
    }
    let alive = true;
    api
      .episodeSource(slug, current)
      .then((s) => {
        if (!alive) return;
        setText(s.text ?? "");
        setSourceKind(s.kind ?? null);
        setApproved(!!s.approved);
      })
      .catch(() => {
        if (!alive) return;
        setText("");
        setSourceKind(null);
        setApproved(false);
      });
    return () => {
      alive = false;
    };
  }, [slug, current]);

  useEffect(() => {
    if (!current) {
      setAssessment(null);
      return;
    }
    let alive = true;
    api
      .assessment(slug, current)
      .then((r) => alive && setAssessment(r.exists ? r.assessment : null))
      .catch(() => alive && setAssessment(null));
    return () => {
      alive = false;
    };
  }, [slug, current, assessNote]);

  async function openAssessment() {
    if (!current) return;
    setAssessBusy(true);
    setAssessError(null);
    setAssessNote(null);
    try {
      const r = await api.runAssessment(slug, current, { dry: true });
      setAssessPrompt({ system: String(r.system ?? ""), user: String(r.user ?? "") });
      setAssessOpen(true);
    } catch (e) {
      setAssessError(String(e));
    } finally {
      setAssessBusy(false);
    }
  }

  async function submitAssessment(apply: boolean) {
    if (!current) return;
    setAssessBusy(true);
    setAssessError(null);
    try {
      const r = await api.runAssessment(slug, current, { reply: assessReply, apply });
      setAssessment(r.assessment);
      setAssessReply("");
      setAssessOpen(false);
      setAssessNote(
        apply
          ? `판정 완료 — ${r.assessment.episode_pages}페이지·${r.assessment.panel_range.min}~${r.assessment.panel_range.max}컷을 프로젝트 설정에 적용했습니다.`
          : `판정 완료 — ${r.assessment.episode_pages}페이지. 설정에 적용하려면 아래 버튼을 누르세요.`
      );
      onCreated(current);
    } catch (e) {
      setAssessError(String(e));
    } finally {
      setAssessBusy(false);
    }
  }

  async function applyAssessment() {
    if (!assessment) return;
    setAssessBusy(true);
    setAssessError(null);
    try {
      await api.patchProject(slug, {
        episode_pages: assessment.episode_pages,
        panels: {
          min: assessment.panel_range?.min ?? 3,
          max: assessment.panel_range?.max ?? 5,
        },
      });
      setAssessNote(
        `${assessment.episode_pages}페이지·${assessment.panel_range?.min}~${assessment.panel_range?.max}컷을 프로젝트 설정에 적용했습니다.`
      );
      onCreated(current ?? "");
    } catch (e) {
      setAssessError(String(e));
    } finally {
      setAssessBusy(false);
    }
  }

  async function saveText() {
    if (!current) return;
    setBusyLocal(true);
    setLocalError(null);
    setLocalNote(null);
    try {
      await api.saveEpisodeSource(slug, current, { text, mode: "provided" });
      setSourceKind("novel");
      setApproved(true);
      setLocalNote("저장했습니다.");
      onCreated(current);
    } catch (e) {
      setLocalError(String(e));
    } finally {
      setBusyLocal(false);
    }
  }

  async function generateNovel() {
    if (!current) return;
    setBusyLocal(true);
    setLocalError(null);
    setLocalNote(null);
    try {
      await api.saveEpisodeSource(slug, current, { text, mode: "brief", origin: "premise" });
      const r = await api.runStage({ slug, stage: briefStage, episode: current });
      if ((r as any).dry) {
        setLocalNote("프롬프트 확인만 했습니다.");
      } else {
        const s = await api.episodeSource(slug, current);
        setText(s.text ?? "");
        setSourceKind(s.kind ?? "novel");
        setApproved(!!s.approved);
        setLocalNote((r as any).note ? `AI 생성 완료: ${(r as any).note}` : "AI가 소설을 생성했습니다.");
        onCreated(current);
      }
    } catch (e) {
      setLocalError(String(e));
    } finally {
      setBusyLocal(false);
    }
  }

  async function createEpisode() {
    const body: NewEpisodeIn = {
      id: epDraft.id,
      title: epDraft.title,
      source_origin: epDraft.route,
      story: epDraft.story || null,
    };
    setBusyLocal(true);
    setLocalError(null);
    try {
      await api.createEpisode(slug, body);
      onCreated(epDraft.id);
      onEp(epDraft.id);
      setAdding(false);
      setEpDraft({
        id: `ep${String((project?.episodes.length ?? 0) + 2).padStart(2, "0")}`,
        title: { ko: "", en: "", ja: "" },
        route: "provided",
        story: "",
      });
    } catch (e) {
      setLocalError(String(e));
    } finally {
      setBusyLocal(false);
    }
  }

  if (!current) {
    return (
      <div className="stack" style={{ gap: "var(--s-4)" }}>
        <div className="card stack">
          <strong>에피소드가 없습니다</strong>
          <span className="muted" style={{ fontSize: "var(--text-sm)" }}>
            이번 화의 스토리를 붙여넣거나, 아이디어를 적고 AI로 소설을 생성할 수 있습니다.
          </span>
        </div>
        <EpisodeForm
          draft={epDraft}
          setDraft={setEpDraft}
          busy={busyAll}
          onCreate={() => createEpisode()}
          error={error || localError}
          note={note || localNote}
        />
      </div>
    );
  }

  return (
    <div className="stack" style={{ gap: "var(--s-4)" }}>
      <div className="actionbar">
        <div className="actionbar-state">
          <strong style={{ fontSize: "var(--text-lg)" }}>{isComic ? "브리프" : "스토리"}</strong>
          <span className="chip">에피소드 {current}</span>
          {approved ? <span className="chip chip--ok">저장됨</span> : <span className="chip chip--warn">미저장</span>}
          {sourceKind === "brief" && <span className="chip">아이디어</span>}
          <span className="actionbar-msg">
            {approved ? "현재 원문 있음 — 아래 확인" : "현재 원문 없음 — 붙여넣고 저장"}
          </span>
        </div>
        <div className="row" style={{ flexWrap: "wrap", justifyContent: "flex-end" }}>
          {episodes.length > 1 && (
            <label className="row" style={{ gap: "var(--s-2)", fontSize: "var(--text-sm)" }}>
              <span className="muted">에피소드</span>
              <select value={current} onChange={(e) => onEp(e.target.value)}>
                {episodes.map((e) => (
                  <option key={e.id} value={e.id}>
                    {e.id}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button type="button" className="btn" onClick={saveText} disabled={busyAll || !current || !text.trim()}>
            저장
          </button>
          <button type="button" className="btn btn--primary" onClick={generateNovel} disabled={busyAll || !current || !text.trim()}>
            {busyAll ? "생성 중…" : isComic ? "AI로 브리프 생성" : "AI로 소설 생성"}
          </button>
        </div>
      </div>

      <div className="story-cols">
      <div className="card stack">
        <div className="field" style={{ marginBottom: 0 }}>
          <label htmlFor="story-text">현재 원문</label>
          <textarea
            id="story-text"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={"소설 본문을 붙여넣거나, 어떤 이야기인지 적어주세요."}
            spellCheck={false}
            style={{ minHeight: 320, fontFamily: "inherit", lineHeight: 1.6 }}
          />
        </div>

        {(error || localError) && <Note tone="bad">{error || localError}</Note>}
        {(note || localNote) && <Note tone="ok">{note || localNote}</Note>}
      </div>

      <div className="stack-tight">
      <div className="card stack-tight">
        <div className="between" style={{ alignItems: "center", gap: "var(--s-2)", flexWrap: "wrap" }}>
          <strong style={{ fontSize: "var(--text-sm)" }}>AI 원고 판정 — 페이지 수·컷 범위</strong>
          <span className="row" style={{ gap: "var(--s-2)", flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn"
              onClick={openAssessment}
              disabled={busyAll || !text.trim()}
              title="원고를 읽고 이 이야기에 맞는 페이지 수와 컷 범위를 판정합니다"
            >
              {assessBusy ? "준비 중…" : assessment ? "다시 판정" : "AI 판정 프롬프트"}
            </button>
            {assessment && (
              <button type="button" className="btn" onClick={applyAssessment} disabled={assessBusy}>
                프로젝트 설정에 적용
              </button>
            )}
            {assessment && onStep && (
              <button type="button" className="btn btn--primary" onClick={() => onStep(2)}>
                2단계 설정으로 →
              </button>
            )}
          </span>
        </div>

        {assessment ? (
          <div className="stack-tight">
            <div className="row" style={{ gap: "var(--s-2)", flexWrap: "wrap" }}>
              <span className="chip chip--ok">{assessment.episode_pages}페이지</span>
              {assessment.band && (
                <span className="chip">
                  하한 {assessment.band.floor} · 표준 {assessment.band.recommended} · 상한 {assessment.band.ceiling}
                </span>
              )}
              {assessment.band && (
                <span className="chip">{assessment.band.density} · {assessment.band.chars.toLocaleString()}자 · {assessment.band.beat_count}비트</span>
              )}
              {assessment.panel_range && (
                <span className="chip">{assessment.panel_range.min}~{assessment.panel_range.max}컷</span>
              )}
              {Array.isArray(assessment.cast) && (
                <span className="chip">캐스트 {assessment.cast.length}</span>
              )}
              {Array.isArray(assessment.content_flags) && assessment.content_flags.length > 0 && (
                <span className="chip chip--warn">{assessment.content_flags.join(" · ")}</span>
              )}
            </div>
            <p className="muted" style={{ margin: 0, fontSize: "var(--text-sm)" }}>
              {assessment.page_total_basis}
            </p>
            {assessment.panel_range?.basis && (
              <p className="muted" style={{ margin: 0, fontSize: "var(--text-sm)" }}>
                컷 범위: {assessment.panel_range.basis}
              </p>
            )}
            {Array.isArray(assessment.page_breakdown) && (
              <details>
                <summary className="muted" style={{ fontSize: "var(--text-sm)", cursor: "pointer" }}>
                  페이지 브레이크다운 {assessment.page_breakdown.length}장
                </summary>
                <ol className="mono" style={{ fontSize: "var(--text-sm)", margin: "var(--s-2) 0 0" }}>
                  {assessment.page_breakdown.map((p: any) => (
                    <li key={p.page}>
                      {p.page}p — {p.beat}
                      {p.page_type ? ` [${p.page_type}]` : ""}
                    </li>
                  ))}
                </ol>
              </details>
            )}
            {Array.isArray(assessment.cast) && (
              <p className="muted" style={{ margin: 0, fontSize: "var(--text-sm)" }}>
                캐스트: {assessment.cast.map((c: any) => `${c.label} (${c.id})`).join(" · ")}
              </p>
            )}
          </div>
        ) : (
          <p className="muted" style={{ margin: 0, fontSize: "var(--text-sm)" }}>
            아직 판정이 없습니다. 기본 12페이지를 쓰지 말고, 원고를 읽혀 이 이야기에 맞는 페이지 수를 먼저 정하세요.
          </p>
        )}
        {assessNote && <Note tone="ok">{assessNote}</Note>}
        {assessError && <Note tone="bad">{assessError}</Note>}
      </div>

      <div className="card stack-tight">
        <button type="button" className="btn" onClick={() => setAdding(!adding)} aria-expanded={adding} style={{ justifyContent: "flex-start" }}>
          {adding ? "접기" : "다른 에피소드 추가"}
        </button>
        {adding && (
          <div style={{ marginTop: "var(--s-3)" }}>
            <EpisodeForm
              draft={epDraft}
              setDraft={setEpDraft}
              busy={busyAll}
              onCreate={() => createEpisode()}
              error={localError}
              note={localNote}
            />
          </div>
        )}
      </div>
      </div>
      </div>

      {assessOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="AI 원고 판정"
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
            if (e.target === e.currentTarget && !assessBusy) setAssessOpen(false);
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
              <strong style={{ fontSize: "var(--text-lg)" }}>AI 원고 판정 — 페이지 수 산정</strong>
              <button type="button" className="btn" onClick={() => setAssessOpen(false)} disabled={assessBusy}>
                닫기
              </button>
            </div>
            {assessPrompt && (
              <div className="stack" style={{ gap: "var(--s-3)" }}>
                <div>
                  <div className="muted" style={{ fontSize: "var(--text-sm)", marginBottom: "var(--s-1)", fontWeight: 600 }}>
                    시스템 (규칙/지시)
                  </div>
                  <pre className="rules-pre" style={{ maxHeight: "28vh", overflow: "auto" }}>{assessPrompt.system}</pre>
                </div>
                <div>
                  <div className="muted" style={{ fontSize: "var(--text-sm)", marginBottom: "var(--s-1)", fontWeight: 600 }}>
                    사용자 (원고)
                  </div>
                  <pre className="rules-pre" style={{ maxHeight: "28vh", overflow: "auto" }}>{assessPrompt.user}</pre>
                </div>
              </div>
            )}
            <div className="stack" style={{ gap: "var(--s-2)" }}>
              <div className="muted" style={{ fontSize: "var(--text-sm)", fontWeight: 600 }}>
                답변 — 모델이 낸 판정 JSON을 붙여넣으면 검증하고 저장합니다
              </div>
              <textarea
                value={assessReply}
                onChange={(e) => setAssessReply(e.target.value)}
                rows={10}
                placeholder='{"episode_pages": 12, "page_total_basis": "...", ...}'
                style={{ width: "100%", fontFamily: "var(--font-mono, monospace)", fontSize: "var(--text-sm)" }}
                disabled={assessBusy}
              />
              {assessError && <Note tone="bad">{assessError}</Note>}
              <div className="row" style={{ gap: "var(--s-2)", justifyContent: "flex-end" }}>
                <button
                  type="button"
                  className="btn"
                  onClick={() => void submitAssessment(false)}
                  disabled={assessBusy || !assessReply.trim()}
                >
                  {assessBusy ? "검증 중…" : "판정만 저장"}
                </button>
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={() => void submitAssessment(true)}
                  disabled={assessBusy || !assessReply.trim()}
                >
                  {assessBusy ? "검증 중…" : "판정 + 프로젝트 설정에 적용"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function EpisodeForm({
  draft,
  setDraft,
  busy,
  onCreate,
  error,
  note,
}: {
  draft: EpDraft;
  setDraft: (d: EpDraft) => void;
  busy: boolean;
  onCreate: () => void;
  error: string | null;
  note: string | null;
}) {
  const set = (patch: Partial<EpDraft>) => setDraft({ ...draft, ...patch });
  return (
    <div className="stack">
      <div className="field">
        <label htmlFor="e-id">에피소드 id</label>
        <input id="e-id" value={draft.id} onChange={(e) => set({ id: e.target.value })} />
      </div>

      <div className="field">
        <label>에피소드 제목 (선택)</label>
        <div className="row">
          {(["ko", "en", "ja"] as const).map((l) => (
            <input
              key={l}
              aria-label={`에피소드 제목 ${l}`}
              placeholder={l.toUpperCase()}
              value={draft.title[l]}
              onChange={(e) => set({ title: { ...draft.title, [l]: e.target.value } })}
              style={{ flex: 1 }}
            />
          ))}
        </div>
      </div>

      <div className="field">
        <label htmlFor="e-route">스토리 입력 방식</label>
        <select id="e-route" value={draft.route} onChange={(e) => set({ route: e.target.value })}>
          {ROUTES.map((r) => (
            <option key={r.id} value={r.id}>
              {r.label}
            </option>
          ))}
        </select>
      </div>

      <div className="field">
        <label htmlFor="e-story">내용</label>
        <textarea
          id="e-story"
          value={draft.story}
          onChange={(e) => set({ story: e.target.value })}
          placeholder={
            draft.route === "provided"
              ? "소설 본문을 그대로 붙여넣으세요."
              : "아이디어/전제/장르/개요를 적으세요. 만든 뒤 'AI로 소설 생성'을 사용할 수 있습니다."
          }
          spellCheck={false}
          style={{ minHeight: 180 }}
        />
      </div>

      {error && <Note tone="bad">{error}</Note>}
      {note && <Note tone="ok">{note}</Note>}

      <div className="row">
        <button type="button" className="btn btn--primary" disabled={busy || !draft.story.trim()} onClick={onCreate}>
          에피소드 만들기
        </button>
      </div>
    </div>
  );
}
