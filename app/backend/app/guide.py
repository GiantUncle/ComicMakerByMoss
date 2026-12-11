"""The MCP surface, explained inside MCP.

An agent that starts in this workspace has no other manual: the tool list is
what it sees. This guide is the map - what each area of tools is for, and the
order a pipeline run takes - so the right call is discoverable from the tools
themselves instead of from a file beside them.
"""

GUIDE = {
    "principle": (
        "Everything an agent needs is a tool. To know something, read it with a "
        "tool; to change something, run the tool that owns it; to check, run "
        "verify_run. Never open project files on disk - if a need has no tool, "
        "the tool surface is what gets fixed."
    ),
    "session_start": {
        "what_this_is": (
            "You are continuing a project. Read the current state, then do the "
            "first unfinished stage. This is a runbook, not a history and not "
            "a report of what happened before."
        ),
        "read": [
            "mcp_guide (this guide) FIRST - read session_protocol and fixing_errors before any claim or edit; session memory is not evidence",
            "projects_get {slug} - the settings and languages",
            "stages_status {slug, episode} - the ordered stages, gates and the first one not done",
            "layouts_health {slug, ep} - before any layout work",
            "verify_run {slug, episode} - fresh numbers in THIS session before quoting any count",
        ],
        "then": [
            "1. Take the first stage whose state is not done in stages_status.",
            "2. Read its contract: stages_contract {stage}.",
            "3. Run it: stages_run (dry=true when the stage needs a model reply; write the reply, call again with reply=).",
            "4. Run verify_run {slug, episode}. A stage is done only when its gate is approved and its domain has no error.",
            "5. If an issue names a page and a domain, fix that page or content and re-run the stage; never change the checker, a threshold, or the catalog to silence it.",
        ],
        "layout": (
            "Call layouts_health first. If ok is false, rebuild the catalog "
            "(tools/build_layout_catalog.py); do not reorder cuts. The layout "
            "picker ranks by page_type -> usage (design-layout-catalog.md "
            "§6.3). A fallback is allowed only when the source pattern has no "
            "layout at that page's cut count - for example 5-cut reaction or "
            "transition, 4-cut reveal."
        ),
        "never": (
            "Never edit project files on disk, never invent a layout id, never "
            "write a page the checker has not seen."
        ),
    },
    "read_state": {
        "projects_list": "every project and its episodes",
        "projects_get": "one project's settings",
        "projects_episode_get": "one episode's record",
        "projects_wizard_get": "the wizard's answers and where it stopped",
        "projects_source_get": "the episode's story source (read-only in spirit: the one gate a human owns)",
        "projects_assessment_get": "the AI's story assessment: proposed page count, panel range, page breakdown and cast, with its reasons",
        "stages_status": "each stage's status and gates for an episode",
        "stages_contract": "the rules of one stage, before running it",
        "derive_page": "one stored page rebuilt for a language and tier: cuts, figures (x/y/w/h, the boxes the checker uses), lettering, compiled prompt. BEFORE editing any panel, call this (or pages_get) for that panel and read its shot/object_at/figures/beats - never assume them from another panel",
        "patterns_list": "the cut pattern pool: every reference layout arrangement (searchable by panel_count/orientation/page_type, with dominant cut and reading order) plus distilled staging patterns (narration-first insert, two-shot balloon, closeup beside-head, top-down stack, SFX-with-source). Search patterns before choosing a template or a staging fix; patterns name what exists, they never invent a layout id",
        "derive_templates": "the active layout catalog (the curated 79 main + the non-duplicate extensions) with origin, frequency, usage, restriction group, dominant cut and polygons. Use only an id it returns; never invent one, one composition per episode",
        "derive_tiers": "canvas tiers and their sizes",
        "pages_get": "one page artifact (conti, sheet, art, prompt) or all of them",
        "pages_list": "every page of an episode in one call (kind=summary|conti|sheet|art|prompt|all): counts, smallest type size and layout per page - use it instead of asking page by page",
        "pages_free_space": "FIX-LOOP tool (after issues_explain; see fixing_errors.loop): free x/y ranges where a carrier can sit inside its cut: faces, looking-room and the other texts are subtracted, and `start_ok` marks the ranges on the reading start side. Call this before placing or moving any text - never guess a bbox",
        "pages_density": "FIX-LOOP tool (after issues_explain; see fixing_errors.loop): channel-separated page density (image / lettering / sfx / all): each channel's exact union-area share in a 3x3 page partition, centroid, spread, entropy and fullest/emptiest cells. Evidence for page balance, not a pass/fail verdict - call it before moving figures or carriers to see which channel is crowded and which is empty",
        "pages_place_candidates": "FIX-LOOP tool (after issues_explain; see fixing_errors.loop): scored placements for a carrier at its current size: every position inside its cut passing the lettering hard rules (faces, bodies, looking room, centred, other carriers), ranked by reading-start side, previous/next-node and dialogue-sequence margins, speaker distance, text gap and density improvement, with the current box scored for comparison. A candidate is a shortlist, not an order: simulate it with pages_try_move before applying - never flip a box by eye",
        "pages_try_move": "FIX-LOOP tool (after issues_explain; see fixing_errors.loop): simulate moving one carrier to a candidate bbox (page ratios 'x1,y1,x2,y2') WITHOUT writing anything: returns episode error/warning totals before and after plus the fixed/new error keys. Use it to choose among candidates - apply only a move that reduces errors and adds none, then pages_put and verify_run",
        "bible_get": "the project's cast pool",
        "skills_list": "the shipped and edited skill documents",
        "skills_get_asset": "one skill document by path",
        "projects_history_list": "snapshots that can be restored",
        "favorites_list": "saved layout routes",
        "favorites_get": "one saved layout route by id",
    },
    "do_work": {
        "stages_run": "run one stage for an episode/block; dry=true returns the prompt for stages that need a model reply",
        "stages_retake": "re-run a stage scoped to pages, cuts, ids or a note",
        "stages_retake_cut": "rewrite one cut, then rebuild its page",
        "stages_retemplate": "swap a page's layout template (a named one) and rebuild it",
        "stages_plan_template": "set a page's layout template in its conti (stage 4; the plan holds no layout)",
        "layouts_search": "candidate layouts for a cut count and a focus cut, from the precomputed index: each carries its cut order, every cut's share, and whether it is rows / columns / mixed",
        "layouts_health": "the main catalog's completeness: expected vs active main count, the five-cut counts, and any missing main ids. If ok is false, rebuild the catalog (tools/build_layout_catalog.py); never change pages to fit a broken catalog",
        "pages_relayout": "pick a page's cut layout from the catalog and write it, then rebuild its cut sheet: main first, an extension only when it adds a shape, focus cut in the largest panel, rows by default, no adjacent repeat and no horizontal-three window violation. Use it only when the panel geometry cannot satisfy the cut count/focus/shapes or the page plan changed — never to fix a balloon on a face or a box over 2.5:1. Canonical name: pages_relayout (ignore the pages_relayout_body duplicate)",
        "pages_rewrap": "recompute only a text's line breaks from its words and its box width, never moving the box. Canonical name: pages_rewrap (ignore the pages_rewrap_body duplicate)",
        "stages_orchestrate": "run the stage table in order, stopping where a human must decide",
        "pages_lettering": "place only texts that have no declared bbox; a declared box is the truth and is kept exactly. A text must carry its own bbox: missing is text.not-placed, not a prompt to auto-place. Canonical name: pages_lettering (ignore the pages_lettering_body duplicate)",
        "derive_preview": "draw a compiled prompt without storing anything",
        "derive_comic_page": "recompile one comic page in a language",
        "illustration_generate": "run the illustration pipeline",
    },
    "change_state": {
        "projects_create": "a new project",
        "projects_delete": "delete a project and every file under it",
        "projects_patch": "project settings (canvas, panels, languages...)",
        "projects_episode_create": "a new episode, optionally with its story",
        "projects_source_put": "replace the story source (snapshots first)",
        "projects_assessment_run": "assess the novel and propose the episode's page count, panel range and page breakdown (dry=true returns the prompt; reply= writes it; apply=true copies the values into project.json)",
        "projects_wizard_patch": "the wizard's answers",
        "pages_put": "write one page artifact - an edit that has no stage of its own",
        "pages_reorder_cut": "move a cut to another position in a page's reading order; focus_cuts and every text panel_ref follow, and the old layout is cleared so stage 5 re-picks",
        "bible_put": "the cast pool",
        "bible_upsert_card": "one cast card",
        "bible_delete_card": "remove a cast card",
        "skills_put_asset": "edit a skill document",
        "skills_rollback": "restore one skill document",
        "skills_rollback_all": "restore every skill document",
        "projects_history_restore": "undo a write from a snapshot",
        "favorites_save": "save a layout route",
        "favorites_update": "edit a saved route",
        "favorites_delete": "delete a saved route",
    },
    "check": {
        "verify_run": (
            "the whole episode through the validation core: pass slug+episode. "
            "It returns ok, error_count, warning_count, groups, next, problems, "
            "domains and parts. Every issue carries level, code, page, domain, "
            "where, message; an error also carries why, status, fix_short and "
            "rule_ref. A checker crash is a verify.checker-failed error, never "
            "0/0. Start from next: it is the first issue with a fix path."
        ),
        "issues_explain": (
            "why each issue exists and the exact MCP calls that repair it: "
            "observed vs required evidence, fix options (tool + args + edit), "
            "the stage to rerun, and a status (fixed | unsatisfiable | unmapped "
            "| judged). Filters: codes, pages (comma separated). Read-only."
        ),
        "rules_list": "the validation-rule catalogue: every code and the workflow",
        "rule_get": "one rule by code: invariant, evidence, fix path, never-list",
        "issue_workflow": "the fixed loop: verify -> explain -> fix -> rerun -> verify",
        "stages_review": "a single stage's validation, when deciding on a retake",
    },
    "verification": {
        "core": "layout, lettering, flow, composition, objects, captions.",
        "issue": "level, code, page, domain, where, message, plus why/status/fix_short on errors.",
        "crash": "verify.checker-failed is an error; never treat a failed checker as clean or 0/0.",
        "loop": "verify_run -> issues_explain -> fix options in order -> (carrier move: pages_density + pages_place_candidates + pages_try_move) -> rerun the stage -> verify_run. Never change a checker, a threshold or the catalog to pass.",
        "status": "fixed = a tool path exists; unsatisfiable = report conflict.rules/choices to the human; unmapped = no catalogue entry; judged = warning, report the standard and never invent content.",
    },
    "fixing_errors": {
        "principle": (
            "Zero errors is the target, not an aspiration. When a page will not "
            "reach zero, suspect the search and the tooling FIRST - a missing "
            "candidate, an untried coupled variable, a simulation nobody ran - "
            "before suspecting the page. Report unsatisfiable only with the "
            "searched space stated: which variables were tried, which candidates "
            "the validator rejected, and which two rules remained in conflict."
        ),
        "fixed": [
            "source words, speakers and source narration lines: never invent, delete or rewrite dialogue or narration to pass a check (splitting a line across balloons is presentation, changing the words is not)",
            "a single sentence is never torn across balloons: chain splits only after a sentence end (. ? ! …)",
            "at most 3 spoken balloons (dialogue/thought/shout) per cut; carriers readable at the page type size - split, rewrap or enlarge the cut instead of shrinking type",
            "one layout per episode and no near-duplicate composition; catalog bases are never edited; a focus panel leads the fair share only within the layout policy cap",
            "the novel source file under episodes/<ep>/source/ is read-only",
        ],
        "free_variables": [
            "lettering: bbox position and size, rewrap width and line breaks, chain-splitting at sentence ends, narration placement (including dialogue-free cuts), SFX placement, carrier order via beats (figures and 'text' tokens in reading order)",
            "figures: slot (left/center/right), crop/shot size, facing/eyeline, anchor_of, depth - these move the exact head/body boxes the checker uses, so a balloon problem is often a figure-placement problem seen from the other side",
            "objects: object_at (left/right/top/bottom/center) and object_scale - the object is movable, its box follows object_at, and the lettering keeps clear of that box wherever it sits; moving the object is a first-class fix, not a workaround",
            "speaker/balloon numbering: a speaker and their own balloon may be numbered in either order (beats renumbering) and physically swapped either way - what is forbidden is the balloon crossing over the interlocutor (flow.balloon-past-other), not the pair's own order",
            "reading structure: beats order, dialogue order (boxes must read in the conti's order), cut reorder (pages_reorder_cut renumbers refs and clears the layout for re-picking)",
            "layout: catalog base choice plus continuous resizing - layout.weights and focus_share within policy caps - and orientation/mode; the base is not the geometry",
            "conti structure within the approved plan and the project panel range: merge or split a cut, move a narration or dialogue beat to another cut (stages_retake / pages_put), keeping every source beat covered exactly once",
        ],
        "misconceptions_never": [
            "NEVER treat total dialogue length as a fixed capacity: characters are fixed, presentation is not - split at sentence ends, rewrap, distribute across balloons/cuts, or enlarge the cut with layout weights",
            "NEVER treat a text-only move as the whole fix space: most flow errors are coupled to figure slot/size, beats order or the neighbouring cut - widen the variables before concluding",
            "NEVER call two rules 'in conflict' while neighbouring entities are frozen: start-side vs repeated-rhythm, for example, dissolves by moving a figure slot, changing a shot size, or staggering heights (flat)",
            "NEVER treat a catalog base layout as fixed geometry: weights/focus_share resize it continuously within policy caps, and cut reorder changes which beat owns the large panel",
            "NEVER apply a scored candidate blindly: simulate with pages_try_move (or apply + verify_run) and keep only moves that reduce errors and add none",
            "NEVER declare unsatisfiable from a greedy pass: one failed candidate is evidence about that candidate, not about the page",
            "NEVER treat the speaker <-> own-balloon order as fixed: renumbering beats (either order) and physically swapping their sides are both valid; the error is the balloon crossing over the other person (flow.balloon-past-other), fixable by renumbering or by moving the balloon to the speaker's side",
            "NEVER treat an object as pinned to the centre: object_at/object_scale are free variables - move the object out of the lettering's way instead of forcing the lettering around a centred box",
            "NEVER bury a balloon below its speaker while the top of the cut is free: balloons stack from the top of the panel downward; a lower balloon is only stacking (another balloon already on top, or a chained continuation) - move the balloon up or move the figure instead (flow.balloon-below-speaker)",
            "NEVER separate an SFX from its source: the effect (e.g. a receipt's thud) may be numbered before or after its object/person, but nothing unrelated (narration box, another head) may sit between source and effect in the reading path - renumber beats or move the effect/object so they stay neighbours (flow.sfx-past-other)",
            "NEVER mirror characters silently between cuts or pages: when two or more people share a cut, their established screen relationship (who is screen-left/right of whom, frontal vs back view) carries over until a motivated viewpoint change re-establishes it - a back view or a swapped side must be a deliberate re-staging, not an accident of renumbering",
        ],
        "loop": [
            "1. verify_run + issues_explain for the page: read why/evidence, not just the code. Then derive_page/pages_get for the panel itself (shot, object_at, figures, beats) before touching anything, and patterns_list for a staging/layout pattern that fits.",
            "2. pages_density: see which channel (image/lettering/sfx) is crowded or empty before moving anything.",
            "3. pages_place_candidates for the carrier(s): shortlist only. For start-side errors take best_start_ok; if none exists, the fix is not a move - rewrap/split, move the figure, or change the cut/layout.",
            "4. pages_try_move each shortlisted candidate: keep the best that lowers errors and adds none. A negative-score candidate that still creates errors is a rejection, not a compromise.",
            "5. pages_put the winning edit (bbox and bbox_ratio together), rerun the named stage if the fix says so, then verify_run the episode.",
            "6. If no candidate passes, widen in this order: figure slot/crop/facing -> beats order -> balloon split/rewrap -> narration placement -> layout weights/focus_share or retemplate -> cut reorder -> conti retake within the panel range.",
            "7. Only after that space is tried, report unsatisfiable with the searched space and the conflicting rules. Never change a checker, threshold or catalog to silence an error.",
        ],
    },
    "session_protocol": {
        "why": (
            "Operational rules for working through MCP. Loaded from MCP itself "
            "at session start (this guide, issue_workflow, and the tool "
            "descriptions); session memory is not a substitute."
        ),
        "load_first": [
            "mcp_guide: session_protocol + fixing_errors (fixed vs free variables, misconceptions_never, fix loop)",
            "issue_workflow: the fixed loop verify -> explain -> fix -> rerun -> verify",
            "verify_run for THIS session's numbers; never quote counts from memory or a previous session",
            "issues_explain / rule_get for the specific codes before touching a page",
            "derive_page + pages_get for the specific panel before editing it: confirm shot, object_at, figures and beats from the data - never assume them from another panel or from memory",
        ],
        "mcp_only_project_work": [
            "ALL project work goes through MCP tools: reading (pages_get, derive_page, pages_density, pages_free_space), searching/simulation (pages_place_candidates, pages_try_move, layouts_search), writing (pages_put, pages_relayout, pages_reorder_cut, stages_run/retake/retemplate)",
            "NEVER search, simulate or validate with ad-hoc python scripts, temp copies or direct file edits on the project - if a needed operation has no MCP tool, add the tool to MCP first (that code work is the exception), then use only the tool",
            "temp copies and one-off scripts are not evidence and not a workflow; a result that cannot be reproduced through MCP does not count",
            "every write through MCP takes a history snapshot - verify the snapshot exists (projects_history_list) when reporting what changed",
        ],
        "claim_scope": [
            "State the scope of every claim: 'no REGISTERED error' (verify_run) is not 'no visual problem'; say which one you mean, every time",
            "Visual/quality judgements require looking (preview/screenshot) - the checker does not see tail paths, border glue, or staging taste, and its silence is not approval",
            "Numbers come from a verify_run made in this session, quoted with the call; stale counts from memory are misinformation",
            "If a stage run changed authored fields you did not ask it to change (dialogue order, template, weights), stop, diff via pages_get, restore the authored fields via pages_put, and re-verify before reporting success",
        ],
        "fixing": [
            "zero errors is the target; suspect missing search/tooling before suspecting the page (fixing_errors.principle)",
            "candidates are shortlists: simulate (pages_try_move / layout simulation), apply only verified improvements, re-verify the episode after each page",
            "before concluding, widen coupled variables: figure slot/crop/facing, balloon split at sentence ends / rewrap, narration placement, beats order, layout weights/focus_share, cut reorder, conti retake within plan and panel range",
            "never declare unsatisfiable from a greedy or single-variable pass; report the searched space and the exact conflicting rules instead",
            "never change a checker, threshold or catalog to make an error disappear (strengthening a rule the human asked for is allowed; weakening one to pass is not)",
        ],
        "reporting": [
            "report: fresh verify numbers, what MCP calls were made, what changed (snapshot ids), what remains and why, with searched-space evidence for anything called blocked",
            "if you were wrong, say so in the next message with the corrected scope - do not quietly narrow the earlier claim",
            "warnings are judgement calls, not errors to silence by inventing content; art-not-checked warnings need the drawing stage, not conti edits",
        ],
    },
    "watch": {
        "projects_events": "the project's live feed (SSE): stage start/end and every write, by the UI or an agent",
    },
    "run_order": [
        "NEW PROJECT FROM A NOVEL: follow `story_intake` before any setting. Ask for the novel (paste or file path), save it as the episode source, assess it, report the measured band AND the actual breakdown count to the human, let them confirm or override, apply, then continue to the project settings.",
        "read: mcp_guide, projects_get, stages_status",
        "conti-first: 1 source -> 2 project -> 3 cast (appearance is final here) -> 4 conti (model: panel content, cuts, focus, shapes and dialogue; the page plan is derived inside every conti run) -> 5 layout (fits the conti's shapes; ranks the catalog by the page_type -> usage rule, design-layout-catalog.md §6.3) -> image generation (the prompt is compiled from the conti + sheet, never a numbered stage)",
        "ORDER: write EVERY conti block (1..N, all episode pages). The page plan is re-derived after each conti write, and its gate appears by itself once the last page exists; a plan made from a few pages is a progress report, never approved.",
        "the page count is an AI judgement: after the story exists, run projects_assessment_run (dry=true, then reply=) — it proposes episode_pages, panel_range and a page-by-page breakdown with reasons; apply=true writes them into project.json, and the human approves or overrides before the conti",
        "read the stage's rules: stages_contract {stage}",
        "run it: stages_run (dry=true first for stages that need a model reply; the agent writes the reply and calls again with reply=...)",
        "review: stages_review {stage}",
        "verify: verify_run {slug, episode}",
        "errors: issues_explain {slug, ep, codes?, pages?}; read cause + evidence + fix options. Execute fix[0] (tool + args + edit), rerun the named stage, then verify_run.",
        "tool division: STAGE tools author content (stages_run/retake/contract, stages_retemplate/plan_template for layout choice); CORRECTION tools repair it after explain (pages_density, pages_place_candidates, pages_try_move, pages_free_space, pages_put, pages_relayout, pages_reorder_cut). Do not use correction tools as authoring shortcuts, and do not use a stage run to bypass a fix option.",
        "unsatisfiable/conflict: do not force a page. Report the two rules and the choices to the human.",
        "still failing: stop and report the errors - never write something unchecked",
    ],
    "rules": [
        "the novel source under episodes/<ep>/source/ is the human's: read it, never edit it",
        "a stage's gate is approval: do not run a stage whose input gate is not stamped",
        "writes take a lease: two stage runs on one episode cannot overlap - wait or read",
        "the declared box is truth: a renderer never re-fits words into it; when words do not fit, the text is shortened or the balloon split",
        "a carrier hugs a side of its cut; the middle is the picture (a narration-only cut may centre)",
        "a spoken line is a balloon: dialogue/thought/shout with bubble 'none' is an error, not plain lettering",
        "when type would fall below the readable floor, split the text at a sentence end only - a single sentence is never torn across two balloons (that is an error: enlarge the cut or shorten the line instead)",
        "a cut's beats list orders what the reader meets inside it: a figure id, or 'text' for the next lettering item - describe the character first and the figure leads, quote the line first and the balloon leads",
        "the cut's subject decides the framing: an object cut centres the object (the text moves left/right, never up/down), a character cut is about the person, a background cut is about the place; a bg value alone never makes a cut a background cut",
        "the prompt describes the cast card's visible part, never a bare name: close = hair/face, medium = + upper clothing, full = + trousers/shoes, detail = the part the beat names (shoe, watch, sleeve). A name on screen is fine; the compiled prompt must carry the appearance the shot reveals",
        "the conti's character and dialogue order is the reading plan; if the placed boxes read in a different order the page is wrong (text.out-of-sequence), and the overlay follows the conti instead of re-sorting to the layout",
        "reading flow is a mirrored Z: RTL right-to-left/top-to-bottom, LTR the mirror; doubling back is flow.reversed and moving upward is flow.up, and a character keeps its screen side while the location is unchanged",
        "a cut is balanced: its mass sits on both sides; three or more entities on one line need a central object that fills the cut (`object_scale`); an outer-edge figure looking outward needs `intent`; consecutive cuts vary their rhythm",
        "a cut ends on the left half and the next row starts on the right (RTL; mirror for LTR) - the link between rows resets to the reading side, it never continues across",
        "the active catalog is the curated 79 main + the non-duplicate extensions; pick main first, use an extension only for a purpose the main lacks; five panels is the base (60%), four/six secondary, two/three impact; the picker draws from JSON, not stored previews; never invent an id or add a layout to make a page fit; page_type -> usage is the selection rule (§6.3)",
        "layout policy: horizontal-three needs a 4-page gap and at most 3 per 20 pages, adjacent identical is an error, diagonal pages at most 1 per 20, and five panels is the most common count in a 20+ page plan",
        "conti-first: the conti owns the page break, the cuts, page_type, rhythm, focus_cuts and each cut's shape; the page plan is derived from the conti and may not carry template_suggestion/panel_target; the layout stage fits panels to the conti's shapes and never chooses the story",
        "failures are reported, never silently auto-adjusted",
        "zero errors is the target: when a page will not reach it, suspect the search/tooling first (untried coupled variable, un-simulated candidate), and call a page unsatisfiable only with the searched space stated (guide.fixing_errors)",
        "a candidate is a shortlist, not an instruction: simulate with pages_try_move and keep only moves that reduce errors and add none; a text-only move is never the whole fix space - figure slot/size, beats, split/rewrap, narration placement, layout weights and cut order are all in play",
    ],
    "lettering_load": {
        "what": "How much lettering a page carries. This is a measured STANDARD, not a gate. A silent page — a sneak, a walk, an empty room — may carry zero balloons. Every check below is a WARNING, never an error: it reports the count and the reference band so the author decides, and a warning is never 'fixed' by inventing dialogue the source does not have.",
        "measured": {
            "drama_reference": "14 pages: 5.9 balloons, 0.29 narration, 1.0 SFX over 4.9 cuts (~78 chars/page)",
            "romcom_reference": "8 pages: 7.1 balloons, 0.75 narration, 1.6 SFX over 4.0 cuts (~80 chars/page)",
            "note": "balloon count and characters per balloon trade off: more balloons means fewer characters in each. Total reading load per page stays about the same (~80 chars incl. SFX), so judge a page by load AND split, not by balloon count alone.",
        },
        "normal": "4 balloons/page average, one carrier per cut, SFX on 70% of pages, 10-18 chars per balloon, lettering 8-12% of the page. Drama 5-6 balloons over 4-5 cuts; romcom/gag 6-7 over 3-4 cuts; a quiet page 1 balloon + 2-3 SFX.",
        "silent_page": "allowed. When the scene is deliberately silent, the sound belongs on the art (SFX) and the page must still not read as an empty storyboard. State it in the conti's story_job so the warning is understood, not padded with invented lines.",
        "warnings": {
            "lettering.too-sparse": "fewer carriers than cuts",
            "lettering.few-balloons": "fewer than 0.4 speech balloons per cut",
            "lettering.no-sfx": "an action/montage/process page with no SFX",
            "lettering.reading-load": "under 40 characters on the page",
            "lettering.balloon-coverage": "episode under 4 speech balloons per page",
            "lettering.sfx-coverage": "SFX on under 70% of the episode's pages",
        },
        "fix": "split a long line at a sentence end into connected balloons, add the SFX the beat makes, or move a line to the cut where it lands. Never invent dialogue, never add a balloon to silence a warning, never turn the warning into an error.",
    },
    "layout_failure": {
        "when": "manga-5-layout reports 'no catalog layout fits' or a page fails layout.panel-share / layout.focus-share / layout.panel-too-small",
        "options": [
            "0. layouts_health {slug, ep} FIRST. If ok is false, the main catalog lost layouts (main < the curated 79, five-cut < 56): rebuild it with tools/build_layout_catalog.py. Do not touch a page until this is true — a broken catalog makes a good page look impossible.",
            "1. layouts_search {panel_count, focus_panels, mode} — list the real layouts that can host this page's focus; pick one id, never invent one.",
            "2. pages_reorder_cut {page, from_n, to_n} — move the focus beat to the cut position the layout makes dominant; focus_cuts and text refs follow, the old layout is cleared.",
            "3. Change the page's cut count in the conti (merge two cuts or split one) and re-derive the plan.",
            "4. A focus may lead the fair share by at most 8 points: 3 cuts cap ~41%, 4 cuts ~33%, 5 cuts ~28%, 6 cuts ~25%. With two or three focus cuts there is no single lead: those cuts are the largest and within 10% of each other.",
        ],
        "never": "never add or edit a catalog layout to make a page fit, never dedupe the curated main 79 against itself, never duplicate a composition, never force a balloon into a cut, and never swap a page's layout to fix a balloon on a face, a body overlap or a box over 2.5:1 — move the text box instead.",
    },
    "story_intake": {
        "trigger": (
            "The user wants to start a manga project from a novel, pasted or at a "
            "file path. Do this BEFORE setting the project by hand: page count is "
            "a judgement, not a default."
        ),
        "steps": [
            "1. Ask for the novel: '소설을 붙여넣어 주세요, 또는 파일 경로를 주세요.' Do not ask for page count first — the novel decides it.",
            "2. Create the project (mode=manga) and its episode, and save the novel as episodes/<ep>/source/novel.txt (projects_episode_create with story, or projects_source_put).",
            "3. Call projects_assessment_run {slug, ep, dry:true}. It returns the measured character count, the dialogue share and the density.",
            "4. Read the novel and count the distinct beats. A beat is one user-visible change — a demand, refusal, reveal, reversal, reaction, or a location/time cut that carries new information. A paragraph is not a beat.",
            "5. Read the calibration the dry prompt carries (manga-craft/templates/story-pacing.json): target = ceil4(chars / chars_per_page); floor = ceil4(beats / 2); ceiling = min(32, ceil4(beats)); recommended = clamp(target, floor, ceiling).",
            "6. Write a page-by-page breakdown at the count you are proposing, and report it to the human: measured chars, density, band (floor / recommended / ceiling), the actual number of pages in your breakdown, the cast and the content flags.",
            "7. Ask for confirmation, then treat the answer as the source of truth: the band is advice. Any count in 4..32 is legal — four pages is only the recommended working block, so 21 is legal and its last block is simply short.",
            "8. If the human keeps your number, post the same breakdown. If they choose another, rewrite the breakdown to exactly that count (compress below the band, expand above it) and say so.",
            "9. Post it with projects_assessment_run {reply, apply:true} — this writes assessment.json and copies episode_pages + panel_range into project.json.",
            "10. Project settings (stage 2), bible (3). The cast card is the final appearance — there is no reference-sheet stage.",
            "11. Stage 4 (conti) is per block of four pages: write EVERY block (1..ceil(page_total/4)) first. The layout follows the last block.",
            "12. The page plan is derived inside every conti write — never run manga-6-page-plan by hand. When every page has a conti, the plan is re-derived and plan/APPROVED is stamped automatically; before that it is a progress report and is never approved. Call manga-6-page-plan only to re-derive after deleting/repairing the plan file itself.",
            "13. Then stage 5 layout. The prompt is compiled from the conti + sheet when the image is generated — there is no artwork or prompt stage.",
        ],
        "report_template": (
            "이 원고는 {chars}자, 대사 {share}% ({density})입니다. "
            "권장 밴드는 하한 {floor} · 표준 {recommended} · 상한 {ceiling}페이지이고, "
            "제 브레이크다운은 실제로 {chosen}페이지입니다. {chosen}페이지로 갈까요, "
            "아니면 다른 수로 할까요?"
        ),
        "honesty": (
            "Report the number your breakdown actually has. Never say 16 while "
            "writing 12 pages. If the story needs 20, say 20 even when the "
            "character budget said 16 — and explain which beats forced it."
        ),
        "override": (
            "The floor and ceiling are guidelines, not gates: an override "
            "outside the band is a warning in the assessment, never an error."
        ),
        "settings_defaults": {
            "mode": "manga",
            "languages": {"default": "ko", "all": ["ko", "en", "ja"]},
            "reading_direction": "rtl",
            "writing_direction": "horizontal",
            "canvas": {"tier": "M", "ratio": "a4_portrait"},
            "cut_mode": "balanced",
            "art_style": "fkey_painterly",
            "panels": "from the assessment (3..5 for a dialogue-balanced episode)",
            "episode_pages": "from the assessment (the approved breakdown count)",
            "ask": (
                "기본값은 한국어 · 가로쓰기 · 오른쪽→왼쪽(RTL) · A4 세로 M · "
                "3~5컷 · balanced입니다. 이대로 갈까요? 바꿀 것이 있으면 말씀해 주세요."
            ),
        },
        "settings_checklist": [
            "title + slug (the project folder name)",
            "mode: manga (a cut comic is a different pipeline)",
            "languages: default ko, authored ko/en/ja",
            "reading direction: rtl (right to left)",
            "writing direction: horizontal (Korean) — per text may override to vertical",
            "canvas: tier M, a4_portrait",
            "panel range: the assessment's panel_range (3..5 here)",
            "cut mode: balanced",
            "art style: fkey_painterly",
            "episode_pages: the approved breakdown count (16 here)",
            "then: cast (bible), conti, layout",
        ],
    },
    "subject_rule": {
        "what_the_cut_shows": (
            "Read the cut's shot, characters, bg and beat. `shot: insert` (or "
            "no characters with an object) = object cut. A character carries "
            "the beat = character cut. No character, and the place itself is "
            "the information (establishing shot, background change) = "
            "background cut. A `bg` value only says where the scene is; it "
            "does not make the background the subject."
        ),
        "object": (
            "An object cut puts the object in the centre of the cut. The "
            "lettering may move left or right of it, never up or down, and "
            "must not cover the object."
        ),
        "character": (
            "A character cut is about the person: no background marker. The "
            "lettering must not cover a face, and must not sit between two "
            "figures covering the exchange."
        ),
        "background": (
            "A background cut is one where the place is the subject: no "
            "character carries the beat. Show the background in the area it "
            "occupies, not as a corner tag."
        ),
        "marker": (
            "The preview marks the subject where it will be drawn (`물건` for "
            "an object, `배경` for a background). The marker is the "
            "manuscript's placement note, never a substitute for the image."
        ),
    },
    "reading_rule": {
        "plan": (
            "The conti is the plan. A cut's `beats` list is the reading order "
            "when present and may put a line before a figure. Without beats, "
            "read by position (RTL right-to-left then top-to-bottom); the "
            "`dialogue` order breaks ties between stacked bubbles. "
            "Characters-first is not a rule - dialogue may lead."
        ),
        "place": (
            "The placed boxes must read in that plan: RTL right-to-left then "
            "top-to-bottom; LTR the mirror. Stacked boxes read top to bottom. "
            "Before moving any text, read the actual boxes: `derive_page` gives "
            "each panel's figures x/y/w/h, and `pages_free_space` gives the "
            "ranges that keep a box off every face, off the space a figure "
            "looks into, and off the other texts. Place inside a range whose "
            "`start_ok` is true; never move a box by a centre point."
        ),
        "error": (
            "If the geometry reads in a different order than the conti, "
            "report `text.out-of-sequence`. The overlay follows the conti - it "
            "never re-sorts the story to match the layout."
        ),
        "start": (
            "A page starts at an empty ring: RTL the top-right corner of the "
            "topmost right cut; LTR the top-left corner of the topmost left "
            "cut. Numbering begins at 1 after that ring."
        ),
        "bubbles": (
            "Within a cut the reader meets the rightmost/topmost carrier "
            "first. A balloon's tail names its speaker; the bubble is read "
            "where it sits."
        ),
        "flow": (
            "Inside a cut the chain is a mirrored Z over EVERY node - the "
            "background/object marker, each figure, each carrier: RTL "
            "right-to-left and top-to-bottom, LTR the mirror. Never double "
            "back across the reading direction (an extreme N): RTL moving "
            "left-to-right or LTR moving right-to-left is `flow.reversed`; a "
            "move upward is `flow.up`. A gentle diagonal is allowed when the "
            "vertical drop is at least a quarter of the cut."
        ),
        "sides": (
            "A character keeps their screen side and facing while the "
            "location (bg) stays the same. Swapping sides between cuts is "
            "`character.side-swap`; flipping the gaze is "
            "`character.facing-swap`, unless the location changes."
        ),
        "rows": (
            "A cut's reading ends on the left half (RTL) / right half (LTR). "
            "The next cut is a new horizontal row, so the link to it must go "
            "right (RTL) / left (LTR) to its start, not continue across. A cut "
            "whose chain starts or ends on the wrong side is "
            "`flow.cut-start-side` / `flow.cut-end-side`; a link that goes the "
            "wrong way is `flow.cut-transition`."
        ),
    },
    "composition_rule": {
        "balance": (
            "A cut is balanced when its mass sits on both sides of the cut's "
            "centre. Figures and carriers all on one side leave the other side "
            "empty: `comp.one-sided`. Move a figure or a carrier across."
        ),
        "row": (
            "Three or more entities on one horizontal line are a flat strip "
            "unless a central object fills the cut. Stagger them into a "
            "V/diagonal, or declare `object_scale` on the cut so the object "
            "anchors the row; otherwise `comp.flat-row`."
        ),
        "rhythm": (
            "Consecutive cuts must not repeat the same side/row rhythm: "
            "`comp.repeated-rhythm`. Vary the composition - a page of identical "
            "strips is a failed page even when every box is legal."
        ),
        "gaze": (
            "A character on the outer edge may not look out of the page. Put "
            "the figure at the centre, or declare `intent` on the cut "
            "(recollection, looking away) when the outward gaze is the beat; "
            "otherwise `character.looks-away`."
        ),
        "head_scale": (
            "Head scale is head_height / cut_height: L >= 45%, M >= 22%, "
            "S < 22%. A page must carry at least two of L/M/S "
            "(`page.head-scale-flat`), and when two or more L/M heads exist "
            "they must sit in different thirds of the page width "
            "(`page.head-scale-spread`). The reference alternates one large "
            "face with smaller figures - a page of one zoom is flat. Read the "
            "actual boxes in one call: `pages_free_space` returns every "
            "panel box and its head boxes; `derive_page` returns each cut's "
            "figures x/y/w/h. Never place by a centre point alone."
        ),
    },
    "layout_rule": {
        "catalog": (
            "The main catalog is the 79 source panel templates (RTL, "
            "five-panel-centric). Our 209 layouts are the extension pool: they "
            "fill the 2/3/4/6 shapes the main lacks. The picker draws each "
            "layout from its polygons/boxes on demand - no stored preview images. "
            "`origin` says source vs extension; source entries are read-only."
        ),
        "frequency": (
            "Five panels is the base (60%); four 20%, six 10%, three 8%, two 2% "
            "for impact beats; one is a splash exception. The frequency classes "
            "are Core layout / Standard / Use sparingly / Frequency limited / "
            "Special use. A 20+ page plan must have five panels as its most "
            "common count."
        ),
        "policy": (
            "horizontal-three reuses need 4 intervening pages and at most 3 in "
            "any 20-page window (diagonal variants count together); adjacent "
            "pages may not use the same template; diagonal pages at most 1 per "
            "20. Violations are `layout.repeat-window`, `layout.window-limit`, "
            "`layout.adjacent-identical`, `layout.diagonal-window`, "
            "`layout.panel-mix`."
        ),
        "selection": (
            "Prefer the main catalog; use an extension only when it adds a shape "
            "or purpose. Near-duplicate layouts are pruned (>=0.92 IoU with the "
            "same rows/split). Never invent an id, and never squeeze a page into "
            "a layout that was picked before its content."
        ),
        "order": "panel count -> the page's focus -> the template whose focus cut is the largest -> no episode shape reused",
        "single": "when one cut is the focus, the template's panel at that cut index must be the page's largest (focus share near 55%)",
        "equal": "when two or three cuts are equally central (a montage), focus_panels names them and their panels are the largest and within 10% of each other",
        "orientation": "rows (horizontal bands) is the default for an ordinary page; mixed (a big side panel beside a small column) is only for a character page (focus: person); full-height columns only for an equal montage",
        "no_repeat": "the same page composition, even under another template id, belongs to one page of an episode",
        "weights": (
            "a base template gives only the ARRANGEMENT (rows / columns / mixed "
            "and the cut count). The conti's `layout.weights` give each cut its "
            "share of the page: rows use them as heights, columns as widths. "
            "Set the focus cut's weight near 0.5 so it is the largest panel; "
            "give equal weights for an equal montage. The same base with "
            "different weights is a different page shape, so the catalog never "
            "runs out and a focus cut can be largest at any index."
        ),
        "answer": "layouts_search answers from the index (cut order and each cut's share); pages_relayout picks a base by cut count, writes layout.weights for the focus, and rebuilds the cut sheet",
    },
}
