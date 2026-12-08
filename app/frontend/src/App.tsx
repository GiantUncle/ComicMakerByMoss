import { useEffect, useState } from "react";
import { api, type Lang, type ProjectSummary, type StageStatus } from "./api";
import { applyTheme, loadTheme, THEMES, type Theme } from "./theme";
import { openEpisodeId } from "./lib/project";
import { useLiveFeed, pageOf, type LiveEvent } from "./lib/live";
import AgentFeed from "./components/AgentFeed";
import ProductionBoard from "./components/ProductionBoard";
import ModelMenu from "./components/ModelMenu";
import Projects from "./screens/Projects";
import Illustration from "./screens/Illustration";
import Wizard from "./screens/Wizard";

/**
 * The shell.
 *
 * The flow is read left to right on the production board across the top: each
 * step fills by state, the current step is outlined, and clicking a card opens
 * that step's page below. There is no vertical rail — the order is the point, so
 * it reads as a run of steps, not a menu.
 *
 * `step` drives the main area: null is the project list, 1..N are the steps,
 * -1 is the provider screen, -2 is the illustration tool.
 */

function readUrl() {
  const q = new URLSearchParams(window.location.search);
  const lang = q.get("lang");
  const slug = q.get("project");
  const stepRaw = q.get("step");
  const step = stepRaw === null || stepRaw === "" ? null : Number(stepRaw);
  return {
    lang: lang === "ko" || lang === "en" || lang === "ja" ? (lang as Lang) : ("ko" as Lang),
    slug: slug && slug.trim() ? slug : null,
    step: step !== null && Number.isFinite(step) ? step : null,
  };
}

export default function App() {
  const init = readUrl();
  const [theme, setTheme] = useState<Theme>(loadTheme);
  const [lang, setLang] = useState<Lang>(init.lang);
  const [slug, setSlug] = useState<string | null>(init.slug);
  const [step, setStep] = useState<number | null>(init.step);
  const [project, setProject] = useState<ProjectSummary | null>(null);
  const [stages, setStages] = useState<StageStatus[]>([]);
  const [saved, setSaved] = useState<string | null>(null);
  // a light project switcher — a popover, not a trip to the home page
  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [allProjects, setAllProjects] = useState<ProjectSummary[]>([]);
  // bumped when a step changes the disk (episode created, stage run) so the board refetches
  const [tick, setTick] = useState(0);

  // The live feed. A change made from outside this browser - an agent driving
  // /mcp - used to be invisible until a manual reload, because nothing polls.
  // `follow` carries the page number a change touched, so the step screen can
  // move to where the work is happening instead of waiting to be told.
  const [follow, setFollow] = useState<{ page: number; nonce: number } | null>(null);
  const { events, working, progress, connected } = useLiveFeed(slug, {
    onWrite: (ev: LiveEvent) => {
      setTick((t) => t + 1);
      const page = pageOf(ev);
      if (page) setFollow({ page, nonce: Date.now() });
    },
    onChange: () => setTick((t) => t + 1),
  });

  const live = working
    ? {
        stage: progress?.stage ?? working.stage,
        episode: progress?.episode ?? working.episode,
        block: progress?.block,
        index: progress?.index,
        total: progress?.total,
        label: progress?.label,
        page: progress?.page,
        actor: working.actor,
        since: working.since,
        nonce: tick,
      }
    : null;

  useEffect(() => applyTheme(theme), [theme]);

  // Esc closes the project switcher
  useEffect(() => {
    if (!switcherOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSwitcherOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [switcherOpen]);

  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    if (slug) q.set("project", slug); else q.delete("project");
    if (step !== null) q.set("step", String(step)); else q.delete("step");
    if (lang !== "ko") q.set("lang", lang); else q.delete("lang");
    // wizard-owned params (ep/tab/page/block/tier) are managed by Wizard; preserve them
    const next = `${window.location.pathname}${q.toString() ? `?${q.toString()}` : ""}${window.location.hash}`;
    const cur = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (next !== cur) window.history.replaceState(null, "", next);
  }, [slug, step, lang]);

  // the board and the header both read the project's real state off the disk, so
  // saving a setting inside a step refreshes them on the way out. Stage states
  // are read for the newest episode, because that is the one a user is working on.
  useEffect(() => {
    if (!slug) {
      setProject(null);
      setStages([]);
      setSaved(null);
      return;
    }
    let alive = true;
    api
      .projects()
      .then((all) => {
        if (!alive) return;
        const p = all.find((x) => x.slug === slug) ?? null;
        setProject(p);
        api
          .stages(slug, openEpisodeId(p))
          .then((rows) => alive && setStages(rows))
          .catch(() => alive && setStages([]));
        api
          .wizard(slug)
          .then((w) => alive && setSaved(w.updated ?? null))
          .catch(() => alive && setSaved(null));
      })
      .catch(() => alive && setProject(null));
    return () => {
      alive = false;
    };
  }, [slug, step, tick]);

  // the header always needs to know whether projects exist, even on the home
  // screen with no project open — otherwise the switcher disappears exactly
  // when the user is looking for it.
  useEffect(() => {
    let alive = true;
    api
      .projects()
      .then((all) => alive && setAllProjects(all))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tick, slug]);

  const cycleTheme = () =>
    setTheme(THEMES[(THEMES.findIndex((t) => t.id === theme) + 1) % THEMES.length].id);

  const openProject = (s: string) => {
    setSlug(s);
    setStep(2); // 프로젝트 설정
  };
  const newProject = () => {
    setSwitcherOpen(false);
    setSlug(null);
    setStep(1); // 프로젝트 생성(모드 선택)
  };
  const openSwitcher = () => {
    setSwitcherOpen(true);
    api.projects().then(setAllProjects).catch(() => setAllProjects([]));
  };
  async function removeProject(s: string) {
    const title = allProjects.find((p) => p.slug === s)?.title?.ko || s;
    if (!window.confirm(`프로젝트 '${title}' (${s})와 그 안의 모든 파일을 영구 삭제할까요?\n원고·콘티·프롬프트가 모두 사라집니다.`)) return;
    try {
      await api.deleteProject(s);
      setAllProjects((cur) => cur.filter((p) => p.slug !== s));
      if (s === slug) {
        setSlug(null);
        setStep(null);
        setSwitcherOpen(false);
      }
      setTick((t) => t + 1);
    } catch (e) {
      window.alert(String(e));
    }
  }

  return (
    <div className="shell">
      <header className="appbar">
        <div className="appbar-left">
          <button
            type="button"
            className="brand-btn"
            onClick={() => { setSlug(null); setStep(null); }}
            title="홈(프로젝트 목록)으로"
          >
            <span className="brand-word">ComicMaker</span>
            <span className="brand-line">MOSS-Image 프롬프터</span>
          </button>

          {/* one workspace at a time — the project, or the illustration tool. A
              radio-style pair, not two loose buttons: the inactive side is dimmed
              and clicking it switches back. */}
          <div className="ws-switcher">
            <div className="ws-toggle" role="tablist" aria-label="작업 영역">
              <button
                type="button"
                role="tab"
                aria-selected={step !== -2 && !!slug}
                aria-haspopup="menu"
                aria-expanded={switcherOpen}
                className="ws-tab"
                title={project ? "다른 프로젝트 선택" : "프로젝트 선택"}
                onClick={() => {
                  if (switcherOpen) setSwitcherOpen(false);
                  else openSwitcher();
                }}
              >
                <span className="ws-tab-kind">프로젝트 ▾</span>
                <span className="ws-tab-name">
                  {project
                    ? (project.title?.ko || project.title?.en || project.slug)
                    : allProjects.length
                      ? "프로젝트 선택"
                      : "새 프로젝트"}
                </span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={step === -2}
                className="ws-tab"
                title="프로젝트 없이 일러스트 프롬프트를 즉석에서 만듭니다"
                onClick={() => { setSwitcherOpen(false); setStep(-2); }}
              >
                <span className="ws-tab-kind">도구</span>
                <span className="ws-tab-name">한 장 프롬프트</span>
              </button>
            </div>

            {switcherOpen && (
              <>
                <div className="ws-menu-backdrop" onClick={() => setSwitcherOpen(false)} />
                <div className="ws-menu" role="menu" aria-label="프로젝트 전환">
                  <div className="ws-menu-head">프로젝트 전환</div>
                  {allProjects.length === 0 && <div className="ws-menu-empty muted">프로젝트가 없습니다.</div>}
                  {allProjects.map((p) => (
                    <div key={p.slug} className="ws-menu-row" style={{ display: "flex", gap: 6, alignItems: "center" }}>
                      <button
                        type="button"
                        role="menuitem"
                        className="ws-menu-item"
                        style={{ flex: 1 }}
                        aria-current={p.slug === slug ? "true" : undefined}
                        onClick={() => { setSwitcherOpen(false); openProject(p.slug); }}
                      >
                        <span className="ws-menu-title">{p.title?.ko || p.title?.en || p.slug}</span>
                        <span className="ws-menu-meta">{p.mode} · {p.episodes.length}화</span>
                      </button>
                      <button
                        type="button"
                        className="btn btn--danger"
                        style={{ minHeight: 30, padding: "0 8px", fontSize: "var(--text-sm)" }}
                        title="이 프로젝트를 삭제"
                        onClick={() => void removeProject(p.slug)}
                      >
                        삭제
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="ws-menu-all"
                    onClick={() => { setSwitcherOpen(false); setSlug(null); setStep(null); }}
                  >
                    전체 프로젝트 목록 →
                  </button>
                  <button
                    type="button"
                    className="ws-menu-all"
                    onClick={() => { setSwitcherOpen(false); newProject(); }}
                  >
                    ＋ 새 프로젝트
                  </button>
                </div>
              </>
            )}
          </div>
        </div>

        <div className="appbar-right">
          {saved && (
            <span className="brand-sub" title="프로젝트 설정을 마지막으로 저장한 날짜" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              <span aria-hidden>💾</span> {saved}
            </span>
          )}
          <button className="btn btn--primary" onClick={newProject} title="새 프로젝트 만들기">
            <span aria-hidden>＋</span> 새 프로젝트
          </button>
          <button className="btn" onClick={cycleTheme} title="누르면 테마가 바뀝니다" aria-label="테마 전환">
            <span aria-hidden>{THEMES.find((t) => t.id === theme)?.icon ?? "🎨"}</span>
            {THEMES.find((t) => t.id === theme)?.label ?? theme}
          </button>
          <ModelMenu />
        </div>
      </header>

      {/* the board belongs to a project workspace only — hidden in the tools */}
      {project && typeof step === "number" && step > 0 && (
        <ProductionBoard
          slug={slug}
          mode={project.mode}
          stages={stages}
          current={step}
          onPick={(n) => setStep(n)}
        />
      )}

      <main className="main">
                {step === -2 && <Illustration />}
        {step === null && (
          <Projects lang={lang} onNew={newProject} onOpen={openProject} />
        )}
        {step !== null && step !== -1 && step !== -2 && (
          <Wizard
            lang={lang}
            slug={slug}
            step={step}
            onSlug={setSlug}
            onStep={setStep}
            onLang={setLang}
            onChanged={() => setTick((t) => t + 1)}
            follow={follow}
            live={live}
            liveTick={tick}
          />
        )}
      </main>

      {slug && (
        <AgentFeed events={events} working={working} connected={connected} />
      )}
    </div>
  );
}
