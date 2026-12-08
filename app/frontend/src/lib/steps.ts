/**
 * The steps of one project, in order.
 *
 * 1 스토리 (episode)
 * 2 프로젝트 설정 (project)
 * 3 캐스트 (project)
 * 4 레퍼런스 시트 (project)
 * 5 콘티 (episode)      — AI가 스토리를 페이지로 나누고 컷·모양·대사·연출을 설계.
 *                         페이지 계획은 이 콘티에서 자동 파생되므로 같은 화면에서
 *                         함께 보여준다 (별도 단계·메뉴가 아니다).
 * 6 레이아웃 (episode)   — 콘티의 모양에 맞춰 칸막이를 맞추고, 원고·프롬프트까지
 *
 * Internal creation state may still use step 1 in the wizard when no project exists.
 */

export type Scope = "project" | "episode";

export interface StepMeta {
  n: number;
  label: string;
  scope: Scope;
  /** One line, said out loud, so the order has a reason. */
  blurb: string;
  /** The stage ids that own this step's artifacts. */
  stages: string[];
  /** Shown when the step cannot run yet. */
  needs?: string;
}

export const MANGA_STEPS: StepMeta[] = [
  {
    n: 1,
    label: "스토리",
    scope: "episode",
    blurb:
      "이번 화의 원본 소설을 확정하는 단계입니다. 소설을 직접 붙여넣으면 그대로 쓰고, 전제만 주면 AI가 소설로 쓴 뒤 여기서 잠급니다. 이후 단계는 이 글을 읽고만 씁니다.",
    stages: ["manga-1-source"],
  },
  {
    n: 2,
    label: "프로젝트 설정",
    scope: "project",
    blurb:
      "프로젝트 전체에 적용되는 규칙을 정하는 단계입니다. 제목 · 읽기 방향 · 해상도 · 화풍 · 페이지당 컷 수 범위 · 에피소드당 페이지 수를 정하며, 에피소드가 바뀌어도 다시 정하지 않습니다.",
    stages: [],
  },
  {
    n: 3,
    label: "캐스트",
    scope: "project",
    blurb:
      "등장인물 카드 풀을 만드는 단계입니다. 외형 앵커 · 시그니처 · 묘사를 한 번만 정해두면 이후 모든 에피소드가 같은 인물로 그립니다. 새 인물이 나올 때만 카드를 추가합니다.",
    stages: ["manga-3-bible"],
  },
  {
    n: 4,
    label: "레퍼런스 시트",
    scope: "project",
    blurb:
      "인물마다 기준 시트 문장을 만드는 단계입니다. 이미지 모델이 붙었을 때 이걸 기준 삼아 그립니다. 이미 시트가 있는 인물은 새로 만들지 않습니다.",
    stages: ["manga-4-refsheets"],
  },
  {
    n: 5,
    label: "콘티",
    scope: "episode",
    blurb:
      "스토리를 페이지로 나누고 컷을 실제로 설계하는 단계입니다. 페이지마다 성격(page_type) · 리듬 · 포커스 컷 · 컷마다 필요한 모양(shape)을 정하고, 샷 · 앵글 · 행동(beat)과 대사·내레이션·효과음 3개국어를 적습니다. 레이아웃 템플릿은 여기서 고르지 않습니다 — 컷과 모양이 먼저이고, 칸막이는 그다음 단계가 맞춥니다. 4페이지씩 블록으로 만듭니다. 페이지 계획(페이지 수·역할·읽기 상태·넘김 훅·컷 모양 검사)은 이 콘티에서 자동으로 파생되어 같은 화면 아래에 함께 표시됩니다.",
    stages: ["manga-5-conti"],
  },
  {
    n: 6,
    label: "레이아웃",
    scope: "episode",
    blurb:
      "콘티가 요구한 모양에 맞춰 실제 칸막이를 고르는 단계입니다. 포커스 컷이 가장 큰 패널이 되고 각 컷의 shape를 만족하는 카탈로그 레이아웃을 찾아 패널 상자를 만들고, 이어서 만화가가 페이지를 그리고 코드가 MOSS-Image 프롬프트로 내보냅니다. 맞는 레이아웃이 없으면 페이지를 억지로 끼우지 않고 실패로 보고합니다.",
    stages: ["manga-7-layout", "manga-8-artwork", "manga-9-prompts"],
  },
];

/**
 * comic — a sequence of still frames. It shares the project · cast · sheets
 * steps with manga (2·3·4) but has no cut splitting: its own brief, moment plan,
 * scene and Type C prompt. See docs/design-output-modes.md.
 */
export const COMIC_STEPS: StepMeta[] = [
  {
    n: 1,
    label: "브리프",
    scope: "episode",
    blurb:
      "이 만화의 짧은 순간 이야기를 정하는 단계입니다. 한 장소에서 이어지는 몇 개의 순간을 붙여넣거나, 전제만 주면 AI가 짧은 브리프로 씁니다.",
    stages: ["comic-1-brief"],
  },
  {
    n: 2,
    label: "프로젝트 설정",
    scope: "project",
    blurb:
      "제목 · 해상도 · 화풍을 정합니다. 컷 만화는 페이지마다 정지 프레임 한 컷이라 컷 수 범위는 없습니다.",
    stages: [],
  },
  {
    n: 3,
    label: "캐스트",
    scope: "project",
    blurb:
      "등장인물 카드 풀을 만드는 단계입니다. 만화와 같은 방식으로 외형을 한 번만 정해두면 모든 페이지가 같은 인물로 그려집니다.",
    stages: ["manga-3-bible"],
  },
  {
    n: 4,
    label: "레퍼런스 시트",
    scope: "project",
    blurb:
      "인물마다 기준 시트 문장을 만드는 단계입니다. 만화와 같은 방식입니다.",
    stages: ["manga-4-refsheets"],
  },
  {
    n: 5,
    label: "순간 계획",
    scope: "episode",
    blurb:
      "브리프를 정지 프레임(순간)들로 나누는 단계입니다. 프레임마다 무엇을 보여주고 이전 프레임에서 무엇이 달라지는지, 무슨 말이 오가는지를 정합니다. 컷 분할은 없습니다.",
    stages: ["comic-5-plan"],
  },
  {
    n: 6,
    label: "장면",
    scope: "episode",
    blurb:
      "프레임마다 그림을 글로 그리고 대사·내레이션을 3개국어로 씁니다.",
    stages: ["comic-6-scene"],
  },
  {
    n: 7,
    label: "프롬프트",
    scope: "episode",
    blurb:
      "장면을 MOSS-Image가 바로 읽는 Type C 프롬프트(prompt.txt · negative.txt)로 내보냅니다. 한 페이지 = 한 정지 프레임(canvas: single).",
    stages: ["comic-7-prompts"],
  },
];

export const STEPS = MANGA_STEPS;   // default / back-compat

export function stepsFor(mode?: string | null): StepMeta[] {
  return mode === "comic" ? COMIC_STEPS : MANGA_STEPS;
}

export function stepMeta(n: number, mode?: string | null): StepMeta | undefined {
  return stepsFor(mode).find((s) => s.n === n);
}

export const SCOPE_LABEL: Record<Scope, string> = {
  project: "프로젝트 전체",
  episode: "에피소드마다",
};

export type StageState = "done" | "stale" | "ready" | "waiting" | "skip";

export function stageState(s: string | undefined | null): StageState {
  switch (s) {
    case "done":
      return "done";
    case "stale":
      return "stale";
    case "ready":
      return "ready";
    case "blocked":
    case "waiting":
      return "waiting";
    default:
      return "skip";
  }
}

export const STATE_LABEL: Record<StageState, { text: string; cls: string }> = {
  done: { text: "완료", cls: "chip--ok" },
  stale: { text: "변경됨 · 재작업 필요", cls: "chip--warn" },
  ready: { text: "실행 가능", cls: "" },
  waiting: { text: "다른 단계 먼저", cls: "chip--warn" },
  skip: { text: "이 프로젝트에는 없음", cls: "" },
};

/** "2 · 프로젝트 설정" */
export function stepTitle(n: number): string {
  const s = stepMeta(n);
  return s ? `${s.n} · ${s.label}` : "";
}
