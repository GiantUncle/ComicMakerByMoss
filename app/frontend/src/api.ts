const BASE = import.meta.env.VITE_API ?? "http://localhost:8000";

/** the event stream's origin, for the live feed (EventSource takes a whole URL) */
export const apiBase = BASE;

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(BASE + path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json() as Promise<T>;
}

export type Lang = "ko" | "en" | "ja";

export interface EpisodeSummary {
  id: string;
  title: Record<string, string>;
  page_total: number | null;
  source: boolean;
  plan: boolean;
  pages: number;
}

export interface ProjectSummary {
  slug: string;
  title: Record<string, string>;
  mode: string;
  canvas: { tier: string; ratio: string };
  reading_direction: string;
  writing_direction?: string;
  languages: { default: Lang; all: Lang[] };
  art_style: string;
  panels: { min: number; max: number };
  cut_mode?: string;
  detail_panels?: boolean;
  story_focus?: string;
  episode_pages?: number;
  episodes: EpisodeSummary[];
}

export interface WizardState {
  slug: string;
  mode: string;
  story_route: string | null;
  answers: Record<string, unknown>;
  project_settled: string[];
  episodes: { id: string; phase: number; settled: string[] }[];
  open_episode?: string;
  updated: string;
}

export interface NewProjectIn {
  slug: string;
  title: { ko: string; en: string; ja: string };
  mode: string;
  languages: { default: Lang; all: Lang[] };
  reading_direction: string;
  writing_direction?: string;
  canvas: { tier: string; ratio: string };
  art_style: string;
  panels: { min: number; max: number };
  cut_mode: string;
  detail_panels: boolean;
  story_focus: string;
  episode_pages: number;
}

export interface NewEpisodeIn {
  id: string;
  title: { ko: string; en: string; ja: string };
  source_origin: string;
  story: string | null;
}

export interface StageStatus {
  id: string;
  n: number;
  scope: string;
  mode: string;
  state: "done" | "stale" | "ready" | "waiting" | "not-for-this-project";
  reason: string;
  gate: string | null;
  outputs: string[];
}

export interface ReviewIssue {
  level: "error" | "warning";
  code: string;
  where: string;
  message: string;
}

export interface StageRun {
  stage: string;
  dry?: boolean;
  note?: string;
  files?: string[];
  warnings?: string[];
  issues?: ReviewIssue[];
}

export interface Snapshot {
  id: string;
  stage: string;
  note: string;
  episode?: string | null;
  time: string;
  files: string[];
}

export interface StageReview {
  stage: string;
  exists: boolean;
  files: string[];
  issues: ReviewIssue[];
  error_count: number;
  warning_count: number;
  summary: Record<string, unknown>;
  history?: Snapshot[];
  updated_at?: string | null;
  stale?: boolean;
  stale_pages?: number[];
  stale_reason?: string | null;
}

export interface BibleCard {
  id: string;
  name?: Record<string, string>;
  role?: Record<string, string>;
  age_phrase?: string;
  anchors?: string[];
  signature?: string;
  body?: string;
  default_outfit?: string;
  descriptor?: string;
  identifier_label?: string;
  consistency_risk?: string;
  first_seen_episode?: string;
  reference?: { sheet?: string | null; approved?: boolean };
}

export interface BiblePool {
  characters: BibleCard[];
  objects: BibleCard[];
}

export interface BibleState {
  pool: BiblePool;
  issues: ReviewIssue[];
  error_count: number;
  warning_count: number;
}

export interface OrchestrateRow {
  stage: string;
  n: number;
  block?: number;
  status: "ok" | "done-skip" | "blocked" | "skipped" | "error";
  note?: string;
  errors?: number;
}

export interface OrchestrateResult {
  ok: boolean;
  episode?: string;
  stopped_at?: string;
  log: OrchestrateRow[];
}

export interface IllustrationResult {
  draft: Record<string, unknown>;
  prompt: string;
  negative: string;
  issues: ReviewIssue[];
  ok: boolean;
  canvas_tier: string;
  art_style: string;
}

export interface ComicPageResult {
  lang: string;
  tier: string;
  prompt: string;
  negative: string;
  preview: PreviewModel;
  characters: string[];
}

export interface Favorite {
  id: string;
  title: string;
  kind: string;
  canvas_tier: string;
  art_style: string;
  brief: string;
  source: string;
  tags: string[];
  created: string;
  updated: string;
}

export interface FavoriteBody extends Favorite {
  prompt?: string;
  negative?: string;
  draft?: Record<string, unknown>;
}



export interface ModelGroup {
  provider: string;
  label: string;
  configured: boolean;
  fetched: string | null;
  models: string[];
  favorites: string[];
  selected: string | null;
}

export interface ModelCatalog {
  groups: ModelGroup[];
  active: { provider?: string; model?: string };
}



export interface SkillAsset {
  path: string;
  kind: string;
  edited: boolean;
  bytes: number;
}

export interface SkillAssetBody {
  path: string;
  edited: boolean;
  origin: string;
  content: string;
}

export interface Figure {
  id: string;
  x: number;
  y: number;
  w: number;
  h: number;
  /** the shot this body was framed for; a body may overflow its panel */
  crop?: string;
  facing?: "left" | "right" | "front";
  /** 1 = foreground, less = further back */
  depth?: number;
  /** the face the cut asks for (neutral | smile | surprised | angry | sad | shy) */
  expression?: string;
  /** declared panel breakout: this figure crosses its frame into the
      neighbouring empty space (drawn unclipped, over the next cut) */
  breakout?: boolean;
}

/** A cut's reading job, read off the conti by the backend. */
export interface PanelMeta {
  n: number;
  bbox: [number, number, number, number];
  shot?: string | null;
  angle?: string | null;
  transition?: string | null;
  anchor_of?: string | null;
  characters: string[];
  dialogue?: string[];
  beat?: string;
  bg?: string;
  object_at?: "top" | "bottom" | "left" | "right" | "center" | "outside";
  object_scale?: number;
  ref_ids?: string[];
  purposes: string[];
  eyeline?: { subject?: string; dir?: string };
  figures: Figure[];
  /** the cut's own order: a figure id, or "text" for the next text in order */
  beats?: string[];
}

export interface PreviewShape {
  id: number;
  kind: "panel" | "text";
  x: number;
  y: number;
  w: number;
  h: number;
  caption: string;
  // panel
  tag?: string;
  n?: number;
  /** the cut's reading job, in words (derived from the conti) */
  role?: string;
  /** the conti's background/object slug: the cut always shows something */
  bg?: string;
  /** where the object/background sits in the cut when it is the subject;
      "outside" means keep it out of frame entirely (not shown to the reader) */
  object_at?: "top" | "bottom" | "left" | "right" | "center" | "outside";
  /** the cut's object enlargement, as authored (the validator's object box) */
  object_scale?: number;
  /** the cut's referenced entities: characters and objects/props */
  ref_ids?: string[];
  /** the conti's planned text order for this cut (text ids) */
  dialogue?: string[];
  /** the cut's characters, in the conti's own order */
  characters?: string[];
  /** the conti's shot for a panel: insert means the object is the subject */
  shot?: string;
  /** the conti's camera angle for a panel (level | high | low | ...) */
  angle?: string;
  // text
  style?: "balloon" | "rect" | "plain" | "thought";
  text?: string;
  lines?: string[];
  font?: number;
  /** the conti's own direction: true = written down the box, false = across */
  vertical?: boolean;
  figures?: Figure[];
  /** the cut's own order: a figure id, or "text" for the next text in order */
  beats?: string[];
  /** the conti text this shape was compiled from (for validator overlays) */
  ref?: string;
  /** that conti text's kind (dialogue/narration/sfx/sign/...), for overlays
      that must judge diegetic lettering the way the validator does */
  text_kind?: string;
  /** the first balloon of a connected group this one joins */
  chain?: string;
  /** the speaker's character id, from the conti text */
  speaker?: string;
}

export interface PreviewModel {
  width: number;
  height: number;
  shape_count: number;
  panel_count: number;
  text_count: number;
  shapes: PreviewShape[];
  /** the page's reading direction, when the caller knows it */
  reading?: string;
}

/** The shipped sample page, drawn through the same endpoint a real prompt uses. */
export async function loadSample(lang: Lang): Promise<PreviewModel> {
  const prompt = await (await fetch(`${import.meta.env.BASE_URL}sample/${lang}.json`)).text();
  return api.preview(prompt, "M", 992, 1408);
}

export interface VerifyIssue {
  level: string;
  code: string;
  where: string;
  message: string;
}

export interface VerifyResult {
  ok: boolean;
  error_count: number;
  warning_count: number;
  problems?: string[];
  parts: Record<string, { ok: boolean; issues: VerifyIssue[] }>;
}

export const api = {
  preview: (prompt: string, tier = "M", width?: number, height?: number) =>
    req<PreviewModel>("/api/derive/preview", {
      method: "POST",
      body: JSON.stringify({ prompt, tier, width, height }),
    }),

  verifyRun: (slug: string, episode: string) =>
    req<VerifyResult>(
      `/api/verify?slug=${encodeURIComponent(slug)}&episode=${encodeURIComponent(episode)}`,
      { method: "POST" },
    ),

  projects: () => req<ProjectSummary[]>("/api/projects"),
  project: (slug: string) => req<ProjectSummary>(`/api/projects/${slug}`),
  patchProject: (slug: string, patch: object) =>
    req<ProjectSummary>(`/api/projects/${slug}`, { method: "PATCH", body: JSON.stringify(patch) }),
  createProject: (body: NewProjectIn) =>
    req<ProjectSummary>("/api/projects", { method: "POST", body: JSON.stringify(body) }),
  deleteProject: (slug: string) =>
    req<{ ok: boolean; deleted: string }>(`/api/projects/${slug}`, { method: "DELETE" }),

  wizard: (slug: string) => req<WizardState>(`/api/projects/${slug}/wizard`),
  patchWizard: (slug: string, patch: object) =>
    req<WizardState>(`/api/projects/${slug}/wizard`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),

  createEpisode: (slug: string, body: NewEpisodeIn) =>
    req<{ episode: unknown; source: boolean }>(`/api/projects/${slug}/episodes`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  episodeSource: (slug: string, ep: string) =>
    req<{ exists: boolean; text: string; approved: boolean; origin?: string | null; kind?: string | null }>(
      `/api/projects/${slug}/episodes/${ep}/source`
    ),
  assessment: (slug: string, ep: string) =>
    req<{ exists: boolean; assessment: any }>(
      `/api/projects/${slug}/episodes/${ep}/assessment`
    ),
  runAssessment: (slug: string, ep: string, body: { dry?: boolean; reply?: string; apply?: boolean }) =>
    req<any>(`/api/projects/${slug}/episodes/${ep}/assessment`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  saveEpisodeSource: (slug: string, ep: string, body: { text: string; mode?: "provided" | "brief"; origin?: string | null }) =>
    req<{ ok: boolean; mode: string; origin: string }>(`/api/projects/${slug}/episodes/${ep}/source`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  pagePreview: (slug: string, episode: string, page: number, lang: Lang, tier: string) =>
    req<{
      lang: string;
      tier: string;
      prompt: string;
      negative?: string;
      preview: PreviewModel;
      layout: { template_id?: string; size_tier?: string; reading?: string };
      split: "even" | "single";
      reading?: string;
      panel_count: number;
      panels?: PanelMeta[];
    }>("/api/derive/page", {
      method: "POST",
      body: JSON.stringify({ slug, episode, page, lang, tier }),
    }),

  comicPage: (slug: string, episode: string, page: number, lang: string, tier: string) =>
    req<ComicPageResult>("/api/derive/comic-page", {
      method: "POST",
      body: JSON.stringify({ slug, episode, page, lang, tier }),
    }),

  stages: (slug: string, episode?: string | null) =>
    req<StageStatus[]>(
      `/api/stages?slug=${encodeURIComponent(slug)}` +
        (episode ? `&episode=${encodeURIComponent(episode)}` : "")
    ),
  runStage: (body: { slug: string; stage: string; episode?: string | null; block?: number; dry?: boolean; episode_pages?: number | null; pages?: number[]; feedback?: string | null; reply?: string }) =>
    req<StageRun>("/api/stages/run", { method: "POST", body: JSON.stringify(body) }),

  stageReview: (slug: string, stage: string, episode?: string | null, block = 1) =>
    req<StageReview>(
      `/api/stages/review?slug=${encodeURIComponent(slug)}&stage=${encodeURIComponent(stage)}` +
        `&block=${block}` +
        (episode ? `&episode=${encodeURIComponent(episode)}` : "")
    ),
  retakeStage: (body: {
    slug: string;
    stage: string;
    episode?: string | null;
    block?: number;
    feedback?: string;
    pages?: number[];
    ids?: string[];
    episode_pages?: number | null;
  }) => req<StageRun>("/api/stages/retake", { method: "POST", body: JSON.stringify(body) }),

  retakeCut: (body: { slug: string; episode: string; page: number; panel: number; feedback?: string }) =>
    req<{ conti: StageRun; sheet?: StageRun; page: StageRun }>("/api/stages/retake-cut", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  orchestrate: (body: { slug: string; episode?: string | null; from_n?: number; to_n?: number }) =>
    req<OrchestrateResult>("/api/stages/orchestrate", { method: "POST", body: JSON.stringify(body) }),

  templates: (slug?: string) =>
    req<
      {
        id: string;
        name_en: string;
        name_ja: string;
        panels: number;
        tiers: number;
        source?: string;
        detail?: boolean;
        inset?: boolean;
        category?: string;
      }[]
    >("/api/derive/templates" + (slug ? `?slug=${encodeURIComponent(slug)}` : "")),
  retemplate: (body: { slug: string; episode: string; page: number; layout: Record<string, unknown> }) =>
    req<{ conti: StageRun; sheet?: StageRun; page: StageRun; prompt?: StageRun }>("/api/stages/retemplate", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  planTemplate: (body: { slug: string; episode: string; page: number; template_id: string }) =>
    req<{ ok: boolean; page: number; template_id: string }>("/api/stages/plan-template", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  bible: (slug: string) => req<BibleState>(`/api/projects/${slug}/bible`),
  saveCard: (slug: string, body: { bucket: string; card: BibleCard }) =>
    req<{ pool: BiblePool; saved: boolean; issues: ReviewIssue[] }>(
      `/api/projects/${slug}/bible/card`,
      { method: "PUT", body: JSON.stringify(body) }
    ),
  deleteCard: (slug: string, cid: string) =>
    req<{ pool: BiblePool; removed: string }>(`/api/projects/${slug}/bible/card/${cid}`, {
      method: "DELETE",
    }),

  history: (slug: string, stage?: string) =>
    req<Snapshot[]>(
      `/api/projects/${slug}/history` + (stage ? `?stage=${encodeURIComponent(stage)}` : "")
    ),
  restoreHistory: (slug: string, sid: string) =>
    req<{ id: string; stage: string; restored: string[] }>(
      `/api/projects/${slug}/history/${sid}/restore`,
      { method: "POST" }
    ),

  skills: () => req<SkillAsset[]>("/api/skills"),
  skill: (path: string) => req<SkillAssetBody>(`/api/skills/asset?path=${encodeURIComponent(path)}`),
  saveSkill: (path: string, content: string) =>
    req(`/api/skills/asset?path=${encodeURIComponent(path)}`, {
      method: "PUT",
      body: JSON.stringify({ content }),
    }),
  rollbackSkill: (path: string) =>
    req(`/api/skills/rollback?path=${encodeURIComponent(path)}`, { method: "POST" }),
  rollbackAllSkills: () => req("/api/skills/rollback-all", { method: "POST" }),

  generateIllustration: (body: { brief: string; canvas_tier?: string; art_style?: string }) =>
    req<IllustrationResult>("/api/illustration/generate", { method: "POST", body: JSON.stringify(body) }),

  favorites: () => req<Favorite[]>("/api/favorites"),
  favorite: (id: string) => req<FavoriteBody>(`/api/favorites/${id}`),
  saveFavorite: (body: {
    kind: string;
    title: string;
    draft: Record<string, unknown>;
    prompt: string;
    negative: string;
    brief?: string;
    source?: string;
    canvas_tier?: string;
    art_style?: string;
    tags?: string[];
  }) => req<Favorite>("/api/favorites", { method: "POST", body: JSON.stringify(body) }),
  deleteFavorite: (id: string) =>
    req<{ removed: string }>(`/api/favorites/${id}`, { method: "DELETE" }),
  models: () => req<ModelCatalog>("/api/models"),
};
