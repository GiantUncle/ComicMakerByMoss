"""The rule catalogue: one entry per validation code.

Every entry answers three questions in the same shape:

  why       the invariant a cut/page must keep
  fix       the MCP tools that can restore it, in order
  rerun     the stage to run afterwards, then verify_run

The catalogue is the contract between the validators and the explanation
surface. A code with no entry is reported as `unmapped`, never invented.
"""

from __future__ import annotations

from typing import Any

NEVER = [
    "change a checker or a threshold to make the issue disappear",
    "add or edit a catalog layout to fit a page",
    "invent dialogue the source does not have",
    "declare a page unsatisfiable before trying the coupled variables: figure slot/crop/facing, balloon split at sentence ends / rewrap, narration placement, beats order, cut reorder, layout weights/focus_share within policy caps",
    "apply a scored placement candidate blindly: simulate it (pages_try_move) or apply + verify, and keep only moves that reduce errors and add none",
    "treat neighbouring entities as frozen and call the resulting trade-off a rule conflict",
]

# ------------------------------------------------------------------ fixes
def _put(edit: str, when: str) -> dict:
    return {"tool": "pages_put", "args": {"kind": "conti"}, "edit": edit,
            "when": when}


def _retake(when: str) -> dict:
    return {"tool": "stages_retake",
            "args": {"stage": "manga-4-conti"},
            "when": when}


def _relayout(when: str, orientation: str | None = None,
              focus_from_evidence: bool = False) -> dict:
    step: dict = {"tool": "pages_relayout", "args": {}, "when": when}
    if orientation:
        step["args"]["orientation"] = orientation
    if focus_from_evidence:
        step["focus_from_evidence"] = True
    return step


def _retemplate(when: str) -> dict:
    return {"tool": "stages_retemplate", "args": {}, "when": when}


def _lettering(when: str) -> dict:
    return {"tool": "pages_lettering", "args": {}, "when": when}


def _rewrap(edit: str, when: str | None = None) -> dict:
    return {"tool": "pages_rewrap", "args": {}, "edit": edit,
            "when": when or edit}


def _reorder(when: str) -> dict:
    return {"tool": "pages_reorder_cut", "args": {}, "when": when}


RULES: dict[str, dict[str, Any]] = {
    # ------------------------------------------------------------- flow
    "flow.cut-start-side": {
        "domain": "flow", "default_level": "error",
        "title": "컷이 읽기 시작 쪽에서 시작하지 않는다",
        "invariant": "RTL은 첫 캐리어 중심 x ≥ 컷 중심 x, LTR은 반대",
        "fix": [
            _put("pages_place_candidates의 best_start_ok 후보로 texts[first_carrier].bbox를 교체한다",
                 "첫 캐리어가 읽기 끝 절반에 있을 때"),
            _retake("상자와 beats를 함께 다시 써야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "flow.cut-end-side": {
        "domain": "flow", "default_level": "error",
        "title": "컷이 읽기 끝 쪽에서 끝나지 않는다",
        "invariant": "같은 행의 마지막 캐리어는 읽기 반대쪽에서 끝난다",
        "fix": [
            _put("pages_place_candidates의 상위 후보로 texts[last_carrier].bbox를 교체한다 (읽기 끝쪽 점수 항목 확인)",
                 "마지막 캐리어가 읽기 시작 절반에 있을 때"),
            _retake("캐리어 순서 자체가 틀렸을 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "flow.reversed": {
        "domain": "flow", "default_level": "error",
        "title": "읽기선이 읽기 방향으로 되돌아간다",
        "invariant": "한 컷 안/행 사이에서 노드는 오른쪽→왼쪽( RTL)으로만 간다",
        "fix": [
            _put("texts/beats의 순서를 실제 상자 위치와 일치시킨다",
                 "beats가 위치와 반대일 때"),
            _put("pages_place_candidates의 상위 후보로 boxes를 교체해 이전 캐리어 흐름을 지킨다",
                 "상자 자체가 역방향일 때"),
            _retake("인물/텍스트 순서를 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "flow.balloon-past-other": {
        "domain": "flow", "default_level": "error",
        "title": "말풍선이 상대 인물을 넘어섰다",
        "invariant": "발화자의 말풍선은 상대방을 넘어서 들어가지 않는다 (발화자↔자기 말풍선의 순서는 자유, 넘버링을 바꾸든 위치를 바꾸든 성립)",
        "fix": [
            _put("beats 넘버링을 바꿔 말풍선을 발화자 바로 다음에 두거나, 상대방의 발화자 쪽으로 말풍선을 옮긴다",
                 "말풍선이 상대방 너머에 있을 때"),
            _put("pages_place_candidates의 상위 후보로 texts[id].bbox를 교체한다 (상대방 너머 위치는 후보 점수에서 감점됨)",
                 "상자 위치 자체를 바꿀 때"),
            _retake("두 인물의 배치와 대사 순서를 함께 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "flow.sfx-past-other": {
        "domain": "flow", "default_level": "error",
        "title": "효과음이 발생원을 넘어섰다",
        "invariant": "효과음은 그 발생원(물건/인물)과 붙어 있다 - 무관한 엔티티가 발생원과 효과음 사이에 끼지 않는다 (발생원 앞뒤 순서 자체는 자유)",
        "fix": [
            _put("효과음을 발생원 옆으로 옮기거나, 발생원(object_at)을 효과음 쪽으로 옮긴다",
                 "효과음과 발생원 사이에 다른 것이 끼었을 때"),
            _put("beats 넘버링에서 효과음과 발생원을 이웃하게 둔다 (내레이션은 맨 앞으로 빼도 된다)",
                 "넘버링 사이에 무관한 것이 있을 때"),
            _retake("효과음의 발생원과 컷 구도를 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "flow.balloon-below-speaker": {
        "domain": "flow", "default_level": "error",
        "title": "말풍선이 발화자 머리 아래에 묻혔다",
        "invariant": "말풍선은 컷 상단부터 쌓는다 - 상단에 자리가 있는데 발화자 머리 아래에 두지 않는다 (다른 말풍선이 상단을 차지한 경우와 chain 연속만 예외)",
        "fix": [
            _put("pages_place_candidates의 상위 후보로 texts[id].bbox를 상단 쪽으로 교체한다",
                 "상단이 비어 있는데 말풍선이 아래에 있을 때"),
            _put("인물 슬롯/샷 크기를 바꿔 머리를 말풍선 옆으로 옮긴다 (말풍선을 내리는 대신)",
                 "머리 때문에 상단 배치가 막힐 때"),
            _put("chain으로 연결하거나 다른 말풍선이 상단을 차지하게 쌓는다",
                 "아래 배치가 쌓기의 일부일 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "flow.up": {
        "domain": "flow", "default_level": "error",
        "title": "읽기선이 위로 올라간다",
        "invariant": "한 컷 안의 모든 노드(내레이션·효과음·대사·인물·물건)는 위→아래로 읽힌다 - 어떤 캐리어도 흐름 판정에서 빠지지 않는다",
        "fix": [
            _put("texts[id].bbox를 이전 캐리어보다 아래로 옮긴다",
                 "캐리어가 위에 있을 때"),
            _put("beats에서 텍스트를 인물보다 앞에 둔다",
                 "텍스트가 인물 머리 위에 있을 때"),
            _retake("컷 구성 자체를 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "flow.cut-transition": {
        "domain": "flow", "default_level": "error",
        "title": "다음 행이 읽기 시작 쪽으로 리셋되지 않는다",
        "invariant": "새 행의 첫 캐리어는 이전 행의 마지막보다 읽기 시작 쪽에 있다",
        "fix": [
            _put("다음 컷 첫 캐리어를 이전 행 마지막보다 더 오른쪽(RTL)에 둔다",
                 "두 컷이 같은 폭일 때"),
            _reorder("포커스/비트를 다른 컷 위치로 옮겨야 할 때"),
            _retake("행 구성이 바뀌어야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    # ------------------------------------------------------------- text
    "text.covers-figure": {
        "domain": "lettering", "default_level": "error",
        "title": "글자가 인물의 얼굴을 덮는다",
        "invariant": "캐리어 상자와 얼굴 상자의 교차는 0",
        "fix": [
            _put("pages_place_candidates의 상위 후보로 texts[id].bbox를 교체한다 (얼굴 겹침은 후보에서 제외됨)",
                 "상자가 얼굴과 겹칠 때"),
            _rewrap("상자 폭은 그대로 두고 줄바꿈만 다시 한다",
                     "폭이 좁아 줄이 넘칠 때"),
            _retake("컷 구도와 상자를 함께 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.covers-figure-body": {
        "domain": "lettering", "default_level": "error",
        "title": "글자가 인물의 몸을 덮는다",
        "invariant": "캐리어는 인물 옆에 놓이고 몸 위에 놓이지 않는다",
        "fix": [
            _put("pages_place_candidates의 상위 후보로 texts[id].bbox를 교체한다", "몸과 겹칠 때"),
            _rewrap("줄바꿈만 다시 해 상자를 줄인다", "상자가 넓을 때"),
            _retake("컷 구도를 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.covers-object": {
        "domain": "lettering", "default_level": "error",
        "title": "글자가 컷의 중심 오브젝트를 덮는다",
        "invariant": "오브젝트 컷에서 캐리어는 오브젝트의 좌/우, 같은 높이",
        "fix": [
            _put("panels[n].object_at을 left/right로 옮겨 오브젝트를 중앙에서 뺀다",
                 "오브젝트 컷이고 캐리어가 옆에 들어갈 폭이 없을 때"),
            _put("texts[id].bbox를 오브젝트 반대편, 같은 높이로 옮긴다",
                 "오브젝트를 옮긴 뒤"),
            _retake("오브젝트/컷 구도를 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.off-object-axis": {
        "domain": "lettering", "default_level": "error",
        "title": "오브젝트 컷에서 글자가 위/아래로 벗어난다",
        "invariant": "오브젝트 컷의 캐리어는 오브젝트와 같은 높이에 있다",
        "fix": [
            _put("panels[n].object_at을 left/right로 옮긴다", "오브젝트 컷일 때"),
            _put("texts[id].bbox의 y를 오브젝트 중심 높이로 맞춘다",
                 "오브젝트를 옮긴 뒤"),
            _retake("오브젝트 컷 자체를 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.centred-balloon": {
        "domain": "lettering", "default_level": "error",
        "title": "캐리어가 컷의 좌우 중앙에 있다",
        "invariant": "캐리어는 한쪽 면에 붙고 중앙은 그림이 차지한다",
        "fix": [
            _put("pages_place_candidates의 상위 후보로 texts[id].bbox를 교체한다 (중앙 위치는 후보에서 제외됨)", "일반 컷일 때"),
            _put("panels[n].object_at을 left/right로 옮긴다",
                 "오브젝트 컷이고 캐리어가 중앙에 있을 때"),
            _put("내레이션 전용 컷이면 cut.narration=true로 선언한다",
                 "인물 없는 내레이션 컷일 때"),
            _retake("컷 구도를 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.blocks-looking-room": {
        "domain": "lettering", "default_level": "error",
        "title": "시선이 향하는 공간을 글자가 막는다",
        "invariant": "캐리어는 인물이 바라보는 쪽을 비운다",
        "fix": [
            _put("pages_place_candidates의 상위 후보로 texts[id].bbox를 교체한다 (시선 공간 겹침은 후보에서 제외됨)", "시선 공간과 겹칠 때"),
            _put("cut.figures[].slot으로 인물을 반대편에 둔다",
                 "인물 위치를 바꿀 수 있을 때"),
            _retake("시선/구도를 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.page-balance": {
        "domain": "lettering", "default_level": "error",
        "title": "캐리어가 한 밴드에 몰린다",
        "invariant": "페이지의 캐리어가 위/중간/아래로 분산된다",
        "fix": [
            _put("pages_density로 글자 채널의 빈 밴드를 확인하고, pages_place_candidates의 상위 후보로 한두 캐리어의 bbox를 교체한다", "한 밴드에 몰렸을 때"),
            _lettering("빈 컷에 캐리어를 배치해야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.page-balance-horizontal": {
        "domain": "lettering", "default_level": "warning",
        "title": "캐리어가 한쪽에 몰린다",
        "invariant": "페이지의 캐리어가 좌/우로 분산된다",
        "fix": [
            _put("pages_density로 글자 채널의 빈쪽을 확인하고, pages_place_candidates의 상위 후보로 한두 캐리어의 bbox를 교체한다", "한쪽에 몰렸을 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.bad-aspect": {
        "domain": "lettering", "default_level": "error",
        "title": "말풍선 비율이 너무 길다",
        "invariant": "가로 말풍선은 가로:세로 ≤ 2.5:1",
        "fix": [
            _put("texts[id].bbox를 줄이거나 줄을 나눈다", "상자가 2.5:1을 넘을 때"),
            _rewrap("박스 폭에 맞춰 줄바꿈한다", "줄이 짧을 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.not-placed": {
        "domain": "lettering", "default_level": "error",
        "title": "텍스트에 선언된 상자가 없다",
        "invariant": "모든 텍스트는 작가의 bbox를 가진다",
        "fix": [
            _put("texts[id].bbox를 선언한다", "상자가 없을 때"),
            _lettering("작가가 자동 배치를 허용했을 때만"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "text.outside-own-cut": {
        "domain": "lettering", "default_level": "error",
        "title": "텍스트가 자기 컷 밖에 있다",
        "invariant": "캐리어는 자기 컷의 내용 영역 안에 있다",
        "fix": [
            _put("pages_place_candidates의 상위 후보로 texts[id].bbox를 교체한다 (자기 컷 밖 위치는 후보에서 제외됨)", "컷 밖일 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    # ------------------------------------------------------------- layout
    "layout.big-panel-without-focus": {
        "domain": "layout", "default_level": "error",
        "title": "포커스 없는 페이지에 큰 상/하 패널이 있다",
        "invariant": "큰 상/하 패널은 인물/키 모먼트 페이지에만",
        "fix": [
            _relayout("행(rows) 배열로 바꾼다", orientation="rows"),
            _put("focus_cuts와 page_type을 맞춘다", "계획과 선언이 다를 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "layout.focus-not-largest": {
        "domain": "layout", "default_level": "error",
        "title": "대화가 가장 많은 컷이 페이지 최대 패널이 아니다",
        "invariant": "가장 대화가 많은 컷의 패널 면적 ≥ 다른 모든 패널",
        "fix": [
            _relayout("가중치로 가장 대화가 많은 컷을 최대로 만든다",
                      focus_from_evidence=True),
            _put("focus_cuts를 승인된 계획과 맞춘다", "focus 선언이 틀렸을 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "layout.big-side-without-character": {
        "domain": "layout", "default_level": "error",
        "title": "캐릭터 페이지가 아닌데 큰 측면 패널이 있다",
        "invariant": "mixed의 큰 측면 패널은 인물 페이지 전용",
        "fix": [
            _relayout("행(rows) 배열로 바꾼다", orientation="rows"),
            _put("cut 수/page_type을 계획과 맞춘다", "계획과 선언이 다를 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "layout.columns-not-montage": {
        "domain": "layout", "default_level": "error",
        "title": "동등 몽타주가 아닌데 전체 높이 열을 쓴다",
        "invariant": "columns는 equal 몽타주 전용",
        "fix": [
            _retemplate("행 배열로 바꾼다"),
            _relayout("컷 배열을 다시 고른다"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    # ------------------------------------------------------------- composition
    "comp.repeated-rhythm": {
        "domain": "composition", "default_level": "error",
        "title": "연속 컷의 리듬이 같다",
        "invariant": "연속 컷은 side/row 시그니처가 달라야 한다",
        "fix": [
            _put("한 컷의 figure slot 또는 캐리어 bbox를 반대편으로 옮긴다",
                 "두 컷의 질량/행 구성이 같을 때"),
            _retake("컷 구성을 다시 짜야 할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "page.head-scale-flat": {
        "domain": "composition", "default_level": "error",
        "title": "페이지의 머리 크기가 전부 같다",
        "invariant": "페이지는 L(≥45%)·M(≥22%)·S(<22%) 중 2등급 이상을 쓴다",
        "fix": [
            _put("panels[n].shot = 'close' 또는 'extreme_close'로 올려 큰 얼굴을 만든다",
                 "모든 머리가 같은 등급일 때"),
            _put("다른 컷의 panels[n].shot은 'wide'/'medium'으로 유지해 작은 인물을 남긴다",
                 "큰 얼굴을 만든 뒤"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "page.head-scale-spread": {
        "domain": "composition", "default_level": "error",
        "title": "큰 얼굴이 페이지 한쪽에 몰려 있다",
        "invariant": "L/M 큰 얼굴은 페이지의 서로 다른 1/3에 있어야 한다",
        "fix": [
            _put("panels[n].figures[].slot = 'left'|'right'로 큰 얼굴을 다른 1/3로 옮긴다",
                 "큰 얼굴이 같은 세로 1/3에 몰렸을 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "page.clustered-carriers": {
        "domain": "composition", "default_level": "error",
        "title": "페이지의 말풍선이 한쪽에 몰려 있다",
        "invariant": "페이지의 캐리어 중심은 페이지 폭의 30% 이상 퍼져 있다",
        "fix": [
            _put("캐리어 bbox를 컷의 반대편으로 옮겨 페이지 전체에 분포시킨다",
                 "말풍선이 한쪽에 몰렸을 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "comp.one-sided": {
        "domain": "composition", "default_level": "error",
        "title": "컷의 질량이 한쪽에만 있다",
        "invariant": "두 인물/오브젝트 컷은 양쪽에 질량이 있다",
        "fix": [
            _put("캐리어나 figure slot을 반대편으로 옮긴다", "한쪽이 비었을 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "comp.flat-row": {
        "domain": "composition", "default_level": "error",
        "title": "세 개 이상이 한 줄에 평평하게 놓였다",
        "invariant": "3+ 엔티티는 중앙 오브젝트가 컷을 채우거나 V/대각선이어야 한다",
        "fix": [
            _put("object_scale을 키우거나 엔티티를 V/대각선으로 흩는다",
                 "한 줄에 3개 이상일 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "character.breakout-invades": {
        "domain": "composition", "default_level": "error",
        "title": "인물 돌파가 다른 컷을 침범했다",
        "invariant": "돌파한 인물은 빈 영역으로만 나가고 머리는 자기 컷에 남는다",
        "fix": [
            _put("panels[n].figures[].crop/slot을 줄여 돌파 영역을 비게 한다",
                 "이웃 컷의 인물·글자를 덮을 때"),
            _put("figures[].breakout 선언을 지운다", "돌파가 필요 없는 컷일 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "character.breakout-crowded": {
        "domain": "composition", "default_level": "error",
        "title": "돌파한 영역이 과밀하다",
        "invariant": "돌파 영역의 다른 엔티티 피복률은 10% 이하여야 한다",
        "fix": [
            _put("돌파 인물의 crop을 줄이거나 슬롯을 옮겨 빈 영역으로만 나가게 한다",
                 "나간 영역이 다른 요소로 빽빽할 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    "character.breakout-too-many": {
        "domain": "composition", "default_level": "error",
        "title": "페이지에 돌파가 너무 많다",
        "invariant": "한 페이지의 프레임 돌파는 최대 2개까지만 쓴다",
        "fix": [
            _put("가장 강한 강조 순간 하나만 남기고 나머지의 breakout 선언을 지운다",
                 "돌파가 여러 컷에서 겹칠 때"),
        ],
        "rerun": "manga-5-layout",
        "never": NEVER,
    },
    # ------------------------------------------------------------- warnings
    "lettering.too-sparse": {
        "domain": "lettering", "default_level": "warning",
        "title": "컷 수보다 캐리어가 적다",
        "invariant": "측정 기준(경고): 컷당 캐리어 균형",
        "judge": "무음 페이지(몰래 걷기/분위기)는 정당하다. 대사를 지어내지 말고 story_job에 무음을 선언한다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
    "lettering.few-balloons": {
        "domain": "lettering", "default_level": "warning",
        "title": "컷당 말풍선이 적다",
        "invariant": "측정 기준(경고): 컷당 0.4 말풍선",
        "judge": "조용한 장면은 정당하다. 경고를 없애려고 대사를 추가하지 않는다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
    "lettering.reading-load": {
        "domain": "lettering", "default_level": "warning",
        "title": "페이지 읽기량이 기준보다 낮다",
        "invariant": "측정 기준(경고): 대략 40자 이상",
        "judge": "무음/분위기 페이지는 정당하다. story_job에 무음을 선언하고 대사를 지어내지 않는다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
    "lettering.no-sfx": {
        "domain": "lettering", "default_level": "warning",
        "title": "액션/과정 페이지에 SFX가 없다",
        "invariant": "측정 기준(경고): 액션 페이지 SFX",
        "judge": "비트가 내는 소리를 SFX로 적는다. 대사로 대체하지 않는다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
    "lettering.balloon-coverage": {
        "domain": "lettering", "default_level": "warning",
        "title": "에피소드 평균 말풍선이 적다",
        "invariant": "측정 기준(경고): 페이지당 4 말풍선",
        "judge": "에피소드 전체 판단이다. 개별 페이지를 억지로 채우지 않는다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
    "lettering.sfx-coverage": {
        "domain": "lettering", "default_level": "warning",
        "title": "SFX가 있는 페이지 비율이 낮다",
        "invariant": "측정 기준(경고): 70% 페이지",
        "judge": "액션/과정 컷에 비트가 내는 소리를 적는다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
    "art.not-checked": {
        "domain": "art", "default_level": "warning",
        "title": "아트워크 파일이 없어 검사하지 못했다",
        "invariant": "페이지 아트가 있으면 캡션 계약을 검사한다",
        "judge": "아트가 아직 없으면 경고다. 아트를 생성한 뒤 다시 검증한다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
    "conti.focus-shot": {
        "domain": "conti", "default_level": "warning",
        "title": "포커스 컷의 샷이 너무 멀다",
        "invariant": "큰 패널은 close/medium이 어울린다",
        "judge": "character_intro의 wide 전신 컷은 예외다. 페이지를 다시 짜라는 오류가 아니다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
    "page.balance-vertical": {
        "domain": "composition", "default_level": "warning",
        "title": "페이지 질량이 위/아래로 치우쳤다",
        "invariant": "측정 기준(경고): 위/중간/아래 분산",
        "judge": "컷 구도상 정당할 수 있다. pages_density로 그림/글자 채널 중 어느 쪽이 빈 밴드를 만들었는지 확인한 뒤 판단한다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
    "page.balance-horizontal": {
        "domain": "composition", "default_level": "warning",
        "title": "페이지 질량이 좌/우로 치우쳤다",
        "invariant": "측정 기준(경고): 좌/우 분산",
        "judge": "컷 구도상 정당할 수 있다. pages_density로 그림/글자 채널을 따로 보고, 옮길 땐 figure slot 또는 pages_place_candidates 후보로 균형을 본다.",
        "fix": [],
        "rerun": None,
        "never": NEVER,
    },
}


GENERIC: dict[str, Any] = {
    "domain": "conti", "default_level": "error",
    "title": "등록되지 않은 검사 코드",
    "invariant": "이 코드에는 아직 설명/수정 경로가 등록되지 않았다",
    "fix": [],
    "rerun": None,
    "never": NEVER,
    "status": "unmapped",
}

# Every code the checkers can emit gets a domain fix path. The bespoke entries
# above are more precise; this keeps a newly added check explainable on day one
# instead of failing as "unmapped".
_DOMAIN_FIX: dict[str, list[dict]] = {
    "layout": [
        _relayout("page_type에 맞는 기본 배열로 다시 고른다"),
        _put("focus_cuts/cut 수를 승인된 계획과 맞춘다", "계획과 선언이 다를 때"),
    ],
    "flow": [
        _put("boxes와 beats를 읽기 순서에 맞춘다", "순서가 어긋날 때"),
        _retake("컷 순서를 다시 짜야 할 때"),
    ],
    "text": [
        _put("texts[id].bbox를 규칙에 맞게 옮긴다", "상자가 조건을 벗어날 때"),
        _rewrap("줄바꿈만 다시 한다", "폭이 문제일 때"),
    ],
    "lettering": [
        _put("texts[id].bbox를 규칙에 맞게 옮긴다", "상자가 조건을 벗어날 때"),
        _rewrap("줄바꿈만 다시 한다", "폭이 문제일 때"),
    ],
    "comp": [
        _put("figure slot 또는 캐리어를 반대편으로 옮긴다", "질량/리듬이 반복될 때"),
        _retake("컷 구성을 다시 짜야 할 때"),
    ],
    "conti": [_retake("콘티를 다시 쓴다")],
    "plan": [{"tool": "stages_run", "args": {"stage": "manga-6-page-plan"},
              "when": "계획을 다시 파생한다"}],
    "art": [{"tool": "illustration_generate", "args": {},
             "when": "아트를 생성/수정한다"}],
    "prompt": [{"tool": "derive_page", "args": {"lang": "ko"},
                "when": "프롬프트를 다시 컴파일한다"}],
    "captions": [_put("캡션 텍스트를 고친다", "캡션이 계약을 벗어날 때")],
    "objects": [_retake("컷의 오브젝트/캐릭터를 다시 짠다")],
    "system": [{"tool": "verify_run", "args": {},
                "when": "검사기를 다시 실행한다"}],
}
_DOMAIN_RERUN = {
    "layout": "manga-5-layout", "flow": "manga-5-layout",
    "text": "manga-5-layout", "lettering": "manga-5-layout",
    "comp": "manga-5-layout", "conti": "manga-4-conti",
    "plan": "manga-6-page-plan",
}


def _generic_rule(code: str) -> dict[str, Any]:
    domain = str(code).split(".")[0]
    return {
        "domain": domain,
        "default_level": "error",
        "title": code,
        "invariant": "이슈 메시지가 말하는 조건",
        "fix": _DOMAIN_FIX.get(domain, [_retake("해당 페이지를 다시 쓴다")]),
        "rerun": _DOMAIN_RERUN.get(domain),
        "never": NEVER,
    }


def _fill_generic() -> None:
    from .codes import CODES
    for code in CODES:
        RULES.setdefault(code, _generic_rule(code))


_fill_generic()


def rule_for(code: str) -> dict[str, Any]:
    rule = dict(RULES.get(str(code)) or GENERIC)
    rule["code"] = str(code)
    return rule


def codes() -> list[str]:
    return sorted(RULES)


def missing(codes_in: list[str]) -> list[str]:
    return sorted({str(c) for c in codes_in if str(c) not in RULES})
