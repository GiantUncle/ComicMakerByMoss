import { useEffect, useRef, useState } from "react";
import { apiBase } from "../api";

/**
 * The live feed — what the pipeline is doing, as it does it.
 *
 * The app has no polling: a screen reads state when it mounts and refreshes when
 * it changes something itself. A change from outside — an agent driving /mcp —
 * used to be invisible until a manual reload. This opens the backend's event
 * stream for the open project and turns it into things a screen can react to.
 *
 * Three things come out of it:
 *
 *   events    the recent changes, newest first, each with who and what
 *   working   a stage that started and has not ended — minutes long, so the UI
 *             should say who is working rather than look idle
 *   pages     the page number a change touched, for a screen that wants to
 *             follow the work instead of waiting to be told
 */

export type LiveEvent = {
  t: "write" | "stage.start" | "stage.end" | "stage.progress";
  stage?: string;
  note?: string;
  episode?: string | null;
  actor?: string;
  sid?: string;
  files?: string[];
  time?: string;
  block?: number;
  dry?: boolean;
  ok?: boolean;
  dur?: number;
  index?: number;
  total?: number;
  label?: string;
  page?: number;
};

export type Working = { actor: string; stage: string; since: number; episode?: string | null } | null;

export type Progress = {
  stage: string;
  episode?: string | null;
  block?: number;
  index: number;
  total: number;
  label: string;
  page?: number;
  at: number;
} | null;

/** The pages a change touched, read from the file paths it wrote. */
export function pagesOf(ev: LiveEvent): number[] {
  const out = new Set<number>();
  for (const f of ev.files ?? []) {
    const m = /page-(\d{3})\.(?:conti\.json|sheet\.json|art\.json|prompt\.txt|prompt\.json)/.exec(f);
    if (m) out.add(Number(m[1]));
  }
  return [...out].sort((a, b) => a - b);
}

/**
 * The page to follow: the first one a change touched, or null when it touched
 * no page (a source replace, a cast edit). A change spanning several pages —
 * a whole block — follows its first page, which is where the work starts.
 */
export function pageOf(ev: LiveEvent): number | null {
  return pagesOf(ev)[0] ?? null;
}

/** `mcp:opus` reads better as `opus` on a badge; `ui` is the person. */
export function actorLabel(actor?: string): string {
  if (!actor) return "?";
  if (actor === "ui") return "나";
  return actor.replace(/^mcp:/, "");
}

export function actorIsAgent(actor?: string): boolean {
  return Boolean(actor) && actor !== "ui";
}

const MAX_EVENTS = 40;
const RECONNECT_MS = 2000;

export function useLiveFeed(
  slug: string | null,
  opts?: { onWrite?: (ev: LiveEvent) => void; onChange?: (ev: LiveEvent) => void },
) {
  const [events, setEvents] = useState<LiveEvent[]>([]);
  const [working, setWorking] = useState<Working>(null);
  const [progress, setProgress] = useState<Progress>(null);
  const [connected, setConnected] = useState(false);
  // handlers change identity on every render in some screens; the stream must
  // not be torn down and rebuilt for that
  const cb = useRef(opts);
  cb.current = opts;

  useEffect(() => {
    if (!slug) {
      setEvents([]);
      setWorking(null);
      setProgress(null);
      setConnected(false);
      return;
    }
    let alive = true;
    let timer: number | undefined;
    let es: EventSource | undefined;

    const open = () => {
      if (!alive) return;
      es = new EventSource(`${apiBase}/api/projects/${slug}/events`);
      es.onopen = () => alive && setConnected(true);
      es.onerror = () => {
        if (!alive) return;
        setConnected(false);
        es?.close();
        // an agent run outlives a dropped connection, so keep retrying quietly
        timer = window.setTimeout(open, RECONNECT_MS);
      };
      es.onmessage = (e) => {
        if (!alive) return;
        let ev: LiveEvent;
        try {
          ev = JSON.parse(e.data);
        } catch {
          return;
        }
        setEvents((prev) => [ev, ...prev].slice(0, MAX_EVENTS));
        if (ev.t === "stage.start") {
          setWorking({ actor: ev.actor ?? "?", stage: ev.stage ?? "?", since: Date.now(), episode: ev.episode });
          setProgress(null);
        } else if (ev.t === "stage.end") {
          setWorking(null);
          setProgress(null);
        } else if (ev.t === "stage.progress") {
          setProgress({
            stage: ev.stage ?? "?",
            episode: ev.episode,
            block: ev.block,
            index: Number(ev.index ?? 0),
            total: Number(ev.total ?? 0),
            label: ev.label ?? "",
            page: ev.page,
            at: Date.now(),
          });
        }
        if (ev.t === "write") cb.current?.onWrite?.(ev);
        cb.current?.onChange?.(ev);
      };
    };

    open();
    return () => {
      alive = false;
      window.clearTimeout(timer);
      es?.close();
    };
  }, [slug]);

  return { events, working, progress, connected, pageOf };
}