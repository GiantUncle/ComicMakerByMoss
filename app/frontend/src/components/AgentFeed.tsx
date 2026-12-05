import { useEffect, useState } from "react";
import {
  actorIsAgent,
  actorLabel,
  pagesOf,
  type LiveEvent,
  type Working,
} from "../lib/live";

/**
 * The feed strip — what is happening to this project right now.
 *
 * Bottom right, out of the way until something happens. A stage run is minutes
 * long, so the point is not to archive events but to answer one question
 * without leaving the screen: is something being written, by whom, and where.
 * So the strip collapses to a count and grows only on hover or when the work
 * finishes.
 */

function timeOf(ev: LiveEvent): string {
  const t = ev.time ? new Date(ev.time) : null;
  if (!t || Number.isNaN(t.getTime())) return "";
  return t.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function line(ev: LiveEvent): string {
  // one page gets its number; several do not, because the note already names
  // the range ("conti for pages 1..4") and "1p" in front of it reads wrong
  const pages = pagesOf(ev);
  const where = pages.length === 1 ? ` ${pages[0]}p` : "";
  if (ev.t === "stage.start") return `${ev.stage ?? ""}${where} 시작`;
  if (ev.t === "stage.end") return `${ev.stage ?? ""}${where} ${ev.ok === false ? "실패" : "완료"}`;
  return `${ev.stage ?? ""}${where} ${ev.note || "변경"}`;
}

export default function AgentFeed({
  events,
  working,
  connected,
}: {
  events: LiveEvent[];
  working: Working;
  connected: boolean;
}) {
  const [open, setOpen] = useState(false);
  // a stage run is minutes long, so the elapsed seconds must move on their own:
  // without a tick they freeze at whatever they were when the last event landed
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!working) return;
    setNow(Date.now());
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [working?.since, working]);
  if (events.length === 0 && !working) return null;

  const shown = working || events.length > 0;
  const elapsed = working ? Math.max(0, Math.round((now - working.since) / 1000)) : 0;
  const recent = events.slice(0, 6);

  return (
    <div
      className="feed"
      data-open={open || undefined}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        type="button"
        className="feed-head"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        title={open ? "접기" : "작업 피드 펼치기"}
      >
        <span className="feed-dot" data-busy={working ? "on" : connected ? "idle" : "off"} />
        {working ? (
          <span className="feed-line">
            <strong>{actorLabel(working.actor)}</strong>가 {working.stage} 작업 중 · {elapsed}초
          </span>
        ) : (
          <span className="feed-line">
            {connected ? `변경 ${events.length}건` : "연결 끊김 — 다시 시도 중"}
          </span>
        )}
      </button>

      {open && shown && (
        <ul className="feed-list">
          {working && (
            <li className="feed-item feed-item--live">
              <span className="feed-t">{elapsed}초</span>
              <span className="feed-who" data-agent={actorIsAgent(working.actor) ? "on" : undefined}>
                {actorLabel(working.actor)}
              </span>
              <span className="feed-what">{working.stage} 작업 중</span>
            </li>
          )}
          {recent.map((ev, i) => (
            <li key={`${ev.sid ?? ev.time ?? i}-${i}`} className="feed-item">
              <span className="feed-t">{timeOf(ev)}</span>
              <span className="feed-who" data-agent={actorIsAgent(ev.actor) ? "on" : undefined}>
                {actorLabel(ev.actor)}
              </span>
              <span className="feed-what">{line(ev)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}