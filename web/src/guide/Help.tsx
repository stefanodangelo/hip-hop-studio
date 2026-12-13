/**
 * The Help button and its drawer. Ask a question; if the answer is something to do on screen,
 * the drawer steps aside and a guided tour starts. The drawer comes back at the end with the
 * answer and the wiki pages it came from.
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";
import { snapshot } from "./anchors";
import { startTour, type EndReason, type TourHandle } from "./tour";
import type { AskResponse, HelpStatus } from "./types";

export interface GuideScreen {
  id: string;
  label: string;
}

interface Result {
  question: string;
  res: AskResponse;
  screen: GuideScreen;
}

type Phase = { kind: "idle" } | { kind: "asking"; since: number } | { kind: "error"; message: string };

const MAX_HOPS = 3; // screens one question may lead across

const MODE_NOTE: Record<AskResponse["mode"], string> = {
  tour: "",
  answer: "",
  search: "The help model is not answering, so this is the wiki's own text.",
  not_covered: "",
};

const safeUrl = (u: string | null) => (u && /^https?:\/\//i.test(u) ? u : null);

export default function Help({
  screen,
  facts,
  floating = false,
}: {
  screen: GuideScreen;
  facts: string[];
  /** A side pane covers the header, so the button moves onto the pane's own top bar. */
  floating?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<HelpStatus | null>(null);
  const [text, setText] = useState("");
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [result, setResult] = useState<Result | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const screenRef = useRef(screen);
  const factsRef = useRef(facts);
  screenRef.current = screen;
  factsRef.current = facts;
  const tour = useRef<TourHandle | null>(null);
  const abort = useRef<AbortController | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    api.helpStatus().then(setStatus, () => undefined);
    return () => {
      abort.current?.abort();
      tour.current?.stop();
    };
  }, []);
  useEffect(() => {
    if (open) {
      api.helpStatus().then(setStatus, () => undefined);
      input.current?.focus();
    }
  }, [open]);
  useEffect(() => {
    if (phase.kind !== "asking") return;
    const t = window.setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(t);
  }, [phase.kind]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      const typing = el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
      if (e.key === "?" && !typing && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const play = useCallback((res: AskResponse, goal: string, hops: number, before: string[]) => {
    tour.current?.stop();
    setOpen(false);
    tour.current = startTour(
      res,
      {
        onEnd: (reason: EndReason, shown: string[]) => {
          tour.current = null;
          if (reason === "navigated" && hops < MAX_HOPS) {
            // the tour hands over at a new screen: ask for the rest of it there
            window.setTimeout(() => void run(goal, hops + 1, [...before, ...shown]), 450);
          } else setOpen(true);
        },
      },
      { intro: hops === 0 }, // after a hop the person is already mid-tour
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const run = useCallback(
    async (question: string, hops = 0, done: string[] = []) => {
      abort.current?.abort();
      const ac = new AbortController();
      abort.current = ac;
      setPhase({ kind: "asking", since: Date.now() });
      setNow(Date.now());
      const where = screenRef.current;
      try {
        const ui = snapshot(where, factsRef.current);
        const res = await api.helpAsk({ question, ui, continuation: hops ? { goal: question, done } : null }, ac.signal);
        setPhase({ kind: "idle" });
        const hasTour = res.mode === "tour" && res.tour.length > 0;
        if (!hops) setResult({ question, res, screen: where }); // the first answer stays the one shown
        if (hasTour) play(res, question, hops, done);
        else setOpen(true);
      } catch (e) {
        if (ac.signal.aborted) return;
        setPhase({ kind: "error", message: e instanceof Error ? e.message : "Something went wrong." });
        setOpen(true);
      }
    },
    [play],
  );

  const submit = () => {
    const q = text.trim();
    if (q && phase.kind !== "asking") void run(q);
  };
  const cancel = () => {
    abort.current?.abort();
    setPhase({ kind: "idle" });
  };

  if (status && !status.enabled) return null;
  const asking = phase.kind === "asking";
  const secs = phase.kind === "asking" ? Math.max(0, Math.round((now - phase.since) / 1000)) : 0;
  const llm = status?.llm;
  const same = result?.screen.id === screen.id;
  const sources = result?.res.sources ?? [];

  // The header is its own stacking layer, below a side pane, so what must stay above one (the
  // floating button, the drawer, the waiting pill) lives on <body>.
  const place = (button: ReactNode) => (floating ? createPortal(button, document.body) : button);
  return (
    <>
      {place(
      <button
        type="button"
        className={`help-btn ${floating ? "float" : ""}`}
        data-guide-ignore
        aria-expanded={open}
        aria-haspopup="dialog"
        title="Ask the wiki (press ?)"
        onClick={() => setOpen(!open)}
      >
        <span className="q" aria-hidden>
          ?
        </span>
        Help
      </button>,
      )}

      {asking &&
        !open &&
        createPortal(
        <div className="help-pill" role="status" data-guide-ignore>
          Finding the next steps… {secs}s
          <button type="button" className="link" onClick={cancel}>
            Cancel
          </button>
        </div>,
        document.body,
      )}

      {open &&
        createPortal(
        <aside
          className="help-drawer"
          role="dialog"
          aria-label="Help"
          data-guide-ignore
          onKeyDown={(e) => {
            if (e.key === "Escape") setOpen(false);
          }}
        >
          <div className="help-top">
            <h2>Help</h2>
            <button type="button" className="link" onClick={() => setOpen(false)}>
              Close
            </button>
          </div>

          {status && status.wiki.pages === 0 && (
            <p className="banner warn" role="status">
              No wiki pages were found, so there is nothing to answer from.
            </p>
          )}
          {llm && (!llm.reachable || llm.model_present === false) && (
            <p className="banner warn" role="status">
              {llm.detail || "The help model is not answering."} Questions are answered with the wiki's own text, without guided tours.
            </p>
          )}

          <form
            className="help-ask"
            onSubmit={(e) => {
              e.preventDefault();
              submit();
            }}
          >
            <textarea
              ref={input}
              rows={2}
              maxLength={500}
              value={text}
              placeholder="Ask about this app, for example: how do I make the beat moodier?"
              aria-label="Your question"
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  submit();
                }
              }}
            />
            {asking ? (
              <button type="button" onClick={cancel}>
                Cancel
              </button>
            ) : (
              <button type="submit" className="primary" disabled={!text.trim()}>
                Ask
              </button>
            )}
          </form>

          {asking && (
            <p className="muted small" role="status">
              Reading the wiki and the screen… {secs}s. A small model on this computer can take up to a minute.
            </p>
          )}
          {phase.kind === "error" && (
            <p className="banner" role="alert">
              {phase.message}
            </p>
          )}

          {result && !asking && (
            <div className="help-answer">
              <p className="muted small">{result.question}</p>
              {MODE_NOTE[result.res.mode] && <p className="muted small">{MODE_NOTE[result.res.mode]}</p>}
              <div className="help-text">{result.res.answer}</div>
              {result.res.tour.length > 0 && (
                <button
                  type="button"
                  className="primary"
                  disabled={!same}
                  title={same ? undefined : `Open the ${result.screen.label} screen to play this tour.`}
                  onClick={() => play(result.res, result.question, 0, [])}
                >
                  Replay the tour ({result.res.tour.length} {result.res.tour.length === 1 ? "step" : "steps"})
                </button>
              )}
              {result.res.tour.length > 0 && !same && (
                <p className="muted small">This tour is for the {result.screen.label} screen.</p>
              )}
              {result.res.notes.map((n) => (
                <p key={n} className="muted small">
                  {n}
                </p>
              ))}
              {sources.length > 0 && (
                <div className="help-sources">
                  <h3>From the wiki</h3>
                  <ul>
                    {sources.map((s) => {
                      const url = safeUrl(s.url);
                      const name = s.heading && s.heading !== s.title ? `${s.title} › ${s.heading}` : s.title;
                      return (
                        <li key={s.chunk}>
                          {url ? (
                            <a href={url} target="_blank" rel="noopener noreferrer">
                              {name}
                            </a>
                          ) : (
                            name
                          )}
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}
            </div>
          )}
        </aside>,
        document.body,
      )}
    </>
  );
}
