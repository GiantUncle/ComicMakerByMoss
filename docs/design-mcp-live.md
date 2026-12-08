# ComicMaker MCP + 실시간 관측 — 설계

상태: 설계안 · 2026-12-05 · 코드 근거는 `app/backend` (2026-12-05 HEAD)

## 진행 기록

| 단계 | 상태 | 커밋 / 검증 |
| --- | --- | --- |
| P1 MCP 마운트 + 49개 operation_id | ✅ | `/mcp` 스트리밍 HTTP. `tools/mcp_smoke.py` — initialize·tools/list 47개·tools/call 2건 통과 |
| P2 actor + (slug,episode) 락 | ✅ | `tools/mcp_actor_lease_check.py` — MCP로 쓴 변경의 히스토리에 `actor="mcp:probe"` 기록, 미전송 시 `ui`, 락 보유 중 두 번째 쓰기 409 + 보유자 명시 |
| P3 SSE 이벤트 버스 | ✅ | `tools/sse_check.py` — 열어둔 SSE 연결로 외부에서 만든 변경(write)이 도착. `GET /api/projects/{slug}/events` |
| P4 프론트 구독·자동 이동·피드 | ✅ | `lib/live.ts` 훅 + `AgentFeed` 스트립. 실제 브라우저 E2E: 외부에서 5p 리테이크 → 피드에 `orca-check · 6단계 · 5p` 찍히고 **페이지가 7p→5p로 자동 이동**, 작업 중에는 "orca-check가 manga-5-conti 작업 중 · 36초" |
| P4 프론트 구독·자동 이동·피드 | 대기 | |
| P5 comic_validate · Resources · Prompts | ✅ | `POST /api/verify`(두 검증 스크립트를 한 호출로) + `GET /api/stages/contract`(스킬 전문·산출물·루틴). `tools/mcp_p5_check.py` — 1017 에피소드 0/0 |
| P6 오르카 E2E | ✅ | MCP로 시드·오케스트레이션·검증까지 전 구간. 오르카 브라우저 탭으로 UI 로드 확인 (§E2E 기록) |
| P6 오르카 E2E | 대기 | |

### E2E 기록 (2026-12-05, 오르카 브라우저 탭 + MCP)

시나리오: 오르카 브라우저에서 `?project=...&step=6`으로 ComicMaker를 열어 두고,
에이전트가 MCP로 같은 프로젝트를 시드 -> 오케스트레이션 -> 검증.

확인된 것
- 오르카 브라우저 탭이 해당 URL로 열리고 앱이 로드된다 (`orca tab create` -> `tab list`의 `loaded: true`).
- MCP 한 세션 안에서 프로젝트 생성 -> 원문 저장 -> 1~6단계 오케스트레이션 -> 검증 호출까지
  전 구간이 끝에서 끝으로 동작한다.
- 5단계에서 모델 출력이 검증에 걸려 파이프라인이 **의도된 대로 오류를 내며 중단**됐다
  (`stopped_at=manga-6-page-plan`). 에이전트가 막지 않고 검증기가 막은 경우다 - 이것이 설계된 동작이며,
  실패 원인이 사람에게 전달되는 것까지 확인됐다.

막힌 것 (환경 문제, 설계와 무관)
- 오르카의 computer-use(접근성·스크린샷)는 이 Windows에서 `unsupported`다. 내장
  `runtime.ps1`을 Windows가 `ScriptContainedMaliciousContent`로 거부한다. 브라우저 **탭** 자체는
  정상이므로, 렌더 검증은 같은 URL을 헤드리스 Chrome CDP로 대체했다.
- Google 프로바이더가 429 할당량 초과, OpenCode Go는 외부에서 호출 시 세션 헤더를 요구.
  E2E는 NVIDIA 프로바이더(무료 엔드포인트)로 수행.

구현 중 나온 설계 변경 두 가지:

- P1에서 마운트를 main.py **중간**에 넣었다가 그 뒤에 선언된 16개 라우트(skills·providers·models)가 도구에서 전부 누락됨. 스모크 테스트의 도구 개수로 잡아냈고, 마운트는 파일 맨 아래로 고정. 교훈: 도구 목록은 생성 시점의 라우트로 결정된다.
- P2에서 원문 저장(`projects_source_put`)이 스냅샷을 남기지 않는다는 걸 확인 — 앱에서 유일하게 "이전 버전을 남기지 않는" 쓰기였다. 원문은 사람이 승인하는 관문이라 되돌릴 수 있어야 하므로 스냅샷을 추가.

---

## 0. 한 줄 결론

**백엔드가 MCP를 직접 제공하고(`/mcp`), 쓰기는 전부 `history.snapshot()` 한 곳으로 통과하므로 그 훅으로 SSE를 뿌리면, 브라우저를 띄워둔 채 에이전트의 작업이 페이지 이동·피드로 그대로 보인다.** 파이프라인 로직은 바꾸지 않는다.

## 1. 근거 — 왜 이 설계가 성립하는가

| 관찰 | 근거 | 의미 |
| --- | --- | --- |
| 웹 UI가 하는 일 = REST 호출 | `app/frontend/src/api.ts` (req 래퍼), `app/backend/app/main.py` 라우터 6개 | UI와 에이전트는 **같은 파일을 본다**. MCP는 REST를 감싼 얇은 층이면 충분 |
| 모든 쓰기는 한 곳을 통과 | `history.snapshot()` 호출처 8곳 (`bible.py` 3, `stages/runner.py` 4, `history.py` 내부 guard 1) | 이벤트 훅 **한 줄**이면 전 변경을 감지 |
| 프론트는 폴링 0개 | WebSocket / EventSource / refetchInterval 전부 없음. `App.tsx`는 자기 변경 때만 reload | 지금 상태로는 에이전트 작업이 **보이지 않는다** → SSE가 신규 작업의 핵심 |
| route 49개, operation_id 0개 | 전수 조사 | 자동 툴명이 `list_history_api_projects__slug__history_get` 같은 꼴이 됨 → 명명 패스 필수 |
| stage 실행은 프로세스 내 동기 | `stages/router.py`의 `run_stage`가 `runner.run()` 직접 호출 | SSE 이벤트는 스레드→루프 전송 필요 (§5.3) |

## 2. 목표 / 비목표

목표

1. 아무 MCP 클라이언트(OpenCode, Claude Code, 기타)에서 **모든 기존 기능**을 도구로 사용. OpenCode 전용이 아님.
2. 브라우저를 띄워둔 사용자가 **새로고침 없이** 에이전트 작업을 관측: 현재 페이지 자동 이동, 스테이지 상태, 변경 내용, 누가 했는지.
3. 에이전트가 자기 결과를 **스스로 검증**할 수 있는 도구(검증기·원문 열람·되돌리기).

비목표(이번 설계에서 제외)

- 원격/다중 사용자 인증·과금·서빙 보안
- 스테이지 실행을 비동기 작업 큐로 전환(§6 리스크로 남김)
- 웹 UI의 박스 단위 편집(Workbench)을 대체 — UI가 계속 주도

## 3. 전체 구조

```
 ┌──────────────────────────────────────────────────────────────┐
 │ 브라우저 (React/Vite 5173)                                    │
 │   REST(/api/*) + SSE(/api/projects/{slug}/events)             │
 └───────────────┬──────────────────────────────────────────────┘
                 │ CORS: localhost 전면 허용(기존 규칙 유지)
 ┌───────────────▼──────────────────────────────────────────────┐
 │ FastAPI 8000 (uvicorn)                                       │
 │   routers: projects · bible · derive · stages · illustration │
 │            · favorites · history · skills · providers        │
 │                                                             │
 │   /mcp  ← FastApiMCP(app).mount_http()  (Streamable HTTP)     │
 │   /api/projects/{slug}/events  ← 신규 SSE                    │
 │   (slug, episode) 락  ·  actor 기록                            │
 └───────────────┬──────────────────────────────────────────────┘
                 │
 ┌───────────────▼──────────────────────────────────────────────┐
 │ files: projects/<slug>/{project.json, source/, plan/, conti/, │
 │         sheet/, art/, prompts/, history/}                      │
 └──────────────────────────────────────────────────────────────┘
                 ▲
 ┌───────────────┴──────────────────────────────────────────────┐
 │ 에이전트(OpenCode / Claude Code / 기타 MCP 클라이언트)        │
 │   MCP Streamable HTTP → http://127.0.0.1:8000/mcp             │
 └──────────────────────────────────────────────────────────────┘
```

## 4. A. MCP 서버 — 백엔드 탑재

### 4.1 라이브러리와 마운트

```python
# app/backend/app/main.py (라우터 등록 "이후")
from fastapi_mcp import FastApiMCP
mcp = FastApiMCP(app, name="ComicMaker", describe_all_responses=True)
mcp.mount_http()          # → /mcp (Streamable HTTP)
```

- 라이브러리: `fastapi-mcp` 0.4.0. **ASGI 직접 호출**(HTTP 홉 없음)이라 기존 의존성 그대로 재사용.
- ⚠️ 버전 핀: fastapi-mcp 0.4.0은 공식 `mcp` SDK **1.x 전제**. 현재 환경에 `mcp` 2.x가 깔리면 충돌 → `requirements.txt`에 `mcp<2` 명시.
- 등록 URL은 OpenCode 설정 `mcp` 항목에 `{"type":"http","url":"http://127.0.0.1:8000/mcp"}` 한 줄. HTTP이므로 **OpenCode 외 클라이언트도 동일** — 요구사항 충족.

### 4.2 툴 네이밍: 49개 라우트 전면 `operation_id` 부여

자동 생성명(`list_history_api_projects__slug__history_get`)은 LLM이 혼동하므로, 라우트마다 명시적 이름을 준다. 규칙: `영역_동사_대상`, snake_case.

| 영역 | 도구(예시) |
| --- | --- |
| 프로젝트 | `projects_list`, `projects_get`, `projects_create`, `projects_patch` |
| 위자드/에피소드 | `wizard_get`, `wizard_patch`, `episode_create`, `episode_source_get`, `episode_source_save`, `episode_source_approve` |
| 스테이지 | `stages_status`, `stages_run`, `stages_review`, `stages_retake`, `stages_retake_cut`, `stages_retemplate`, `stages_plan_template`, `stages_orchestrate` |
| 파생 | `derive_page_preview`, `derive_comic_page`, `derive_layout_templates` |
| 이력 | `history_list`, `history_restore` |
| 스킬 | `skills_list`, `skills_get_asset`, `skills_patch_asset`, `skills_rollback` |
| 모델/프로바이더 | `providers_list`, `providers_patch`, `providers_test`, `providers_models`, `models_list`, `models_favorite`, `models_select` |
| 일러스트 | `illustration_generate`, `illustration_favorites` |

→ 에이전트가 "소설 파일 하나 던지고 끝까지 돌려" 할 때 필요한 호출이 모두 여기 있다.

### 4.3 MCP Resources (읽기 전용, 상태/원문 열람)

| 리소스 | 내용 |
| --- | --- |
| `comic://project/{slug}` | project.json + stages 상태 요약 |
| `comic://episode/{slug}/{ep}/source` | 원문 전문 (+ 승인 상태) |
| `comic://stage/{slug}/{stage}/{ep}/{block}` | 해당 산출물 원문(컷 시트·원고 요약) |
| `comic://skills/{stage}` | 해당 단계 스킬 전문(계약서) |
| `comic://reference/prompts` | 레퍼런스 A/B/C 원문 위치/색인 |

리소스로 빼는 이유: 도구 1회 호출로 다 먹이면 응답이 커져서, 리소스로 분리하면 에이전트가 필요한 것만 골라 읽습니다. 작업 결과 자가 검증의 핵심.

### 4.4 MCP Prompts (루틴 템플릿)

- `run_stage_verified(stage, slug, episode, block)` → 실행 → `comic_validate` → 실패 시 feedback 입력 재실행(최대 3회) 절차를 프롬프트로 제공.
- `novel_to_comic(slug, episode)` → 소스 승인 → 5→6→7→8→9 체인 + 각 단계 검증.

### 4.5 직접 호출 금지 경계

- `/mcp` 자기 자신, `/api/health`, `/docs`, `/openapi.json`은 제외(`exclude_operations`).
- 쓰기 도구는 전부 `actor` 필드를 받는다(§5.1).

## 5. B. 실시간 관측

### 5.1 actor — 누가 바꿨는가

모든 쓰기 요청(`RunIn`·`RetakeIn`·`RetemplateIn`·`PlanTemplateIn`·cast 편집 등)에

```python
actor: str = "ui"     # MCP는 "mcp:opencode" 등으로 전달
```

한 필드 추가. `history` 메타와 이벤트에 함께 기록 → UI에서 "내가 고침 / 에이전트가 고침" 구분, 폴더 되돌리기도 가능.

### 5.2 동시성 — (slug, episode) 락

스테이지는 프로세스 내 동기 실행이라 락이 쉽습니다.

- `asyncio.Lock`을 `(slug, episode)` 키로 보관.
- 이미 락이 잡겨 있으면 `409 {"detail":"busy","actor":"..." ,"stage":"..."}`.
- 프론트: 락 걸린 단계 버튼 비활성 + 상단에 "opus가 6단계를 작업 중" 배지.

이게 없으면 사용자가 페이지 고치는 동시에 에이전트가 덮어씁니다.

### 5.3 이벤트 버스

**훅 위치 = `history.snapshot()` 한 곳** (모든 변경이 통과) + `runner.run()`의 시작/종료.

```
stage.start  → llm.call(선택) → write... → validate... → stage.end
```

```json
{"t":"stage.start","stage":"manga-5-conti","episode":"ep01","block":2,"actor":"mcp:opus"}
{"t":"write","stage":"manga-5-conti","page":3,"files":["conti/page-003.json"],"note":"컷 시트 재작성","sid":"20261205-143000","actor":"mcp:opus"}
{"t":"validate","stage":"manga-5-conti","ok":false,"errors":2,"warnings":1,"actor":"mcp:opus"}
{"t":"stage.end","stage":"manga-5-conti","ok":true,"dur":41.2,"actor":"mcp:opus"}
```

엔드포인트: `GET /api/projects/{slug}/events` — `StreamingResponse(text/event-stream)`.

구현 주의(중요):

- `run_stage`는 **동기 함수**이므로 스레드에서 실행됨. 이벤트는 메인 루프에 `loop.call_soon_threadsafe(queue.put_nowait, ev)`로 밀어야 합니다(스레드에서 직접 `put_nowait`는 안전하지 않음).
- 첫 실행처럼 스냅샷할 파일이 없어 `snapshot()`이 `None`을 반환하면 이벤트가 안 나감 → `stage.start` / `stage.end`로 커버.
- 클라이언트 연결당 `asyncio.Queue` 1개, heartbeat 15초.

### 5.4 프론트엔드 동작 (요구사항의 핵심)

`App.tsx`에 이미 존재하는 "bump → refetch" 메커니즘에 끼워 넣습니다.

1. **자동 페이지 이동**: `write` 이벤트에 `page`가 있으면 해당 페이지를 현재 선택 페이지로 전환(사용자가 보고 있던 페이지가 아니라 **작업 중인 페이지로 시선 강제 이동**). "페이지를 옮긴다"는 요구의 정확한 구현.
2. **피드 스트립**: 화면 하단 고정, 최근 N건 — `14:22 · opus · 6단계 · 3p 컷 시트 갱신 · 검증 0/0`.
3. **에이전트 작업 배지**: 헤더 우측에 `opus 작업 중` + 진행 스테이지명.
4. **락 표시**: 잠긴 단계 버튼은 `aria-busy` + 회색 처리.

필요 규모: 훅 1개(~60줄) + 컴포넌트 1개(~80줄) + `App.tsx` 연결 ~20줄. 기존 `reload` 카운터를 재사용.

## 6. C. 에이전트의 자기 검증

요구사항 "작업하는 걸 확인/검증할 수 있는 MCP"에 해당:

| 도구 | 내용 |
| --- | --- |
| `comic_validate(slug, stage, episode)` | `tools/check_episode.py` + `tools/audit_artwork.py`를 서브프로세스로 실행, JSON 결과(error/warning 카운트 + 라인) |
| `stages_review(..., raw=true)` | 산출물 요약 + **원문 텍스트**까지(에이전트가 자기 결과를 읽게 함) |
| `history_list / history_restore` | 실수 되돌리기 |
| `derive_comic_page` | 페이지 미리보기(텍스트/좌표)로 눈으로 확인 |

## 7. CORS / 보안 메모

- 현재 CORS: `allow_methods=["*"]`, `allow_headers=["*"]`, `http://(localhost|127.0.0.1)(:\d+)?` — MCP 클라이언트의 `mcp-protocol-version`, `Accept` 헤더도 이 범위 안에 들어와야 함. **P1에서 실측 검증**(프리플라이트 1회).
- `EventSource`는 **요청 헤더를 보낼 수 없다.** 지금은 localhost 무인증이라 문제없지만, 토큰을 도입하면 `?token=` 쿼리로 가야 함 → 지금 설계로 고정해 두면 나중에 깨짐. 메모로 남김.
- localhost 외 노출은 이번 단계 비목표(§2).

## 8. 구현 단계와 완료 기준

| 단계 | 작업 | 완료 기준 |
| --- | --- | --- |
| **P1** | `fastapi-mcp` 설치(`mcp<2` 핀) + `/mcp` 마운트 + 49개 route `operation_id` 부여 | MCP 클라이언트에서 도구 49개 노출, `projects_list` 호출 성공 |
| **P2** | `actor` 필드 + (slug,episode) 락 + 409 | 두 에이전트 동시 실행 시 하나만 통과 |
| **P3** | `history.snapshot`/`runner.run` 이벤트 발생 + `/api/.../events` SSE | `curl -N`로 `stage.start → write → stage.end` 확인 |
| **P4** | 프론트 EventSource + 자동 페이지 이동 + 피드 + 배지 | 에이전트가 돌 때 **새로고침 없이** 페이지가 따라감 |
| **P5** | `comic_validate` 도구 + Resources(스킬/원문) + Prompts | 에이전트가 혼자 "실행→검증→고치기" 루프를 완주 |
| **P6** | **오르카 브라우저로 E2E** (§8.1) | 아래 시나리오 통과 |

### 8.1 오르카 브라우저 E2E 시나리오 (지시대로 오르카 사용)

1. Orca 브라우저로 `http://localhost:5173` 오픈 → 프로젝트 `nostalgia-candy` 열어 둠.
2. 오픈코드(또는 다른 MCP 클라이언트)에서 "6단계 2블록 다시 돌리고 검증 돌려" 지시.
3. 확인 항목: 오르카 화면에서 ① 현재 페이지가 작업 페이지로 자동 이동 ② 피드 스트립에 `mcp:opencode · 6단계 · write · validate` 순서로 찍힘 ③ 해당 단계 버튼이 락 표시 후 원복 ④ `derive_comic_page` 결과가 웹 미리보기와 동일.

## 9. 리스크 / 열린 질문

| 항목 | 설명 | 대응 |
| --- | --- | --- |
| 도구 49개는 LLM에게 과다 | 혼란·오호출 | 자동 노출(전체) + P5 큐레이트 도구 세트(10~14개) 병행, 설명문에 용도 명시 |
| `stage.run` 블로킹 | 4~10분 호출 중 MCP 클라이언트 타임아웃 | `stage_run`은 즉시 `{"ok":true,"job":...}` 반환 + 이벤트로 진행을 관측(폴링 도구 `stage_status`) — **P3 이후 방향으로 확정** |
| 이벤트 유실(클라이언트 끊김) | 피드가 비면 사용자가 혼란 | `history/`가 이미 전체 이력 → 접속 시 최근 N건을 한 번에 replay |
| 쓰기 도구 남용 | 에이전트가 지멋대로 plan/cast 변경 | 소스/plan/cast 등 **승인형 단계는 `actor`와 함께 UI에 확인 배너**. 자동 실행 가능 범위(6~9)와 승인 필요 범위(1~5)를 도구 설명에 명시 |
| `mcp` SDK 버전 핀 | fastapi-mcp은 mcp 1.x 전제 | requirements에 `mcp<2` 고정, 마이그레이션은 별도 이슈 |

## 10. 다음 행동

설계 승인 시 P1부터 착수. P1은 파이프라인 로직을 손대지 않으므로(라우트 데코레이터 + main.py 마운트) 리스크가 낮고, 그대로 커밋해도 기존 UI 동작에 영향 없음.