/**
 * Plays a tour: dims the page, circles one control at a time, says what it does, and waits for
 * the person to do it (or does it for them when they ask). Driver.js draws the overlay and the
 * card; the marks and the waiting are ours.
 */
import { driver, type Driver, type DriveStep } from "driver.js";
import "driver.js/dist/driver.css";
import { hasValue, pointTarget, resolve, setValue, type Found } from "./anchors";
import { Marks } from "./marks";
import type { AskResponse, TourStep } from "./types";

export type EndReason = "done" | "closed" | "navigated";

export interface TourHooks {
  /** The tour is over. `shown` holds the titles of the steps that were played. */
  onEnd(reason: EndReason, shown: string[]): void;
}

export interface TourHandle {
  stop(): void;
}

/** Driver.js puts titles and text in as HTML, and these come from a model, so they are escaped. */
const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] as string);

/**
 * True when an open dialog or pane covers the middle of `el`, so a click would miss it. (While a
 * tour runs, Driver.js switches pointer events off everywhere else, so elementFromPoint cannot be
 * used to ask.)
 */
function covered(el: HTMLElement): boolean {
  const r = el.getBoundingClientRect();
  const x = Math.min(Math.max(r.x + r.width / 2, 1), innerWidth - 1);
  const y = Math.min(Math.max(r.y + r.height / 2, 1), innerHeight - 1);
  const layers = document.querySelectorAll<HTMLElement>('[role="dialog"], [role="alertdialog"], [aria-modal="true"]');
  for (const layer of layers) {
    if (layer.contains(el) || layer.closest("[data-guide-ignore], .driver-popover")) continue;
    const b = layer.getBoundingClientRect();
    if (b.width && x >= b.left && x <= b.right && y >= b.top && y <= b.bottom) return true;
  }
  return false;
}

const POLL_MS = 150;
const SETTLE_MS = 650;

export function startTour(res: AskResponse, hooks: TourHooks, opts: { intro?: boolean } = {}): TourHandle {
  const intro = opts.intro ?? true;
  const marks = new Marks();
  const shown: string[] = [];
  let timers: number[] = [];
  let cleanups: (() => void)[] = [];
  let navigated = false;
  let ended = false;
  let tour: Driver | null = null;

  const reset = () => {
    timers.forEach((t) => clearTimeout(t));
    timers = [];
    cleanups.forEach((c) => c());
    cleanups = [];
    marks.hide();
  };
  const later = (fn: () => void, ms: number) => {
    timers.push(window.setTimeout(fn, ms));
  };

  // one card per step, plus an opening card that says what the tour is for
  const steps: DriveStep[] = [
    ...(intro
      ? [
          {
            popover: {
              title: esc("Here is the plan"),
              description: esc(res.answer),
              nextBtnText: "Show me",
              showButtons: ["next", "close"] as ("next" | "close")[],
            },
            onHighlighted: () => reset(),
          } satisfies DriveStep,
        ]
      : []),
    ...res.tour.map((step, i): DriveStep => {
      const last = i === res.tour.length - 1;
      return {
        element: () => resolve(step.target)?.el as HTMLElement,
        popover: {
          title: esc(step.title),
          description: esc(step.body),
          doneBtnText: "Done",
          showButtons: ["previous", "next", "close"],
        },
        onHighlightStarted: () => reset(),
        onHighlighted: (_el, _s, opts) => play(step, last, opts.driver),
      };
    }),
  ];

  const finish = (reason: EndReason) => {
    if (ended) return;
    ended = true;
    reset();
    marks.destroy();
    hooks.onEnd(reason, shown);
  };

  /** Called once the card for a step is on screen. */
  function play(step: TourStep, last: boolean, d: Driver) {
    reset();
    const found = resolve(step.target);
    if (!found) {
      note(d, "This control is not on screen right now.");
      return;
    }
    if (!shown.includes(step.title)) shown.push(step.title);
    marks.show(pointTarget(found, step.value), step.shape, `${step.target}:${step.title}`);
    const next = d.getState("popover")?.nextButton as HTMLButtonElement | undefined;
    const advance = () => {
      later(() => (last ? d.destroy() : d.moveNext()), SETTLE_MS);
    };

    if (step.action === "choose" || step.action === "set") {
      watchValue(found, step, d, advance, next);
    } else if (step.action === "click") {
      watchClick(found, step, last, d, advance, next);
    } else if (step.already) {
      note(d, "Already set.");
    }
  }

  function watchValue(found: Found, step: TourStep, d: Driver, advance: () => void, next?: HTMLButtonElement) {
    const value = step.value ?? "";
    const verb = step.action === "set" ? `Set it to ${value}` : `Choose ${value}`;
    if (step.already || hasValue(found, value)) {
      note(d, `Already ${value}.`, true);
      return;
    }
    const hidden = covered(pointTarget(found, value));
    const status = note(d, hidden ? `${verb}. It is behind another panel right now, so` : `${verb}, or`);
    const button = action(d, "Do it for me", () => {
      const fresh = resolve(step.target);
      if (!fresh || !setValue(fresh, value)) note(d, "Could not do that one. Please do it by hand.");
    });
    if (next) next.textContent = "Skip";
    let finished = false;
    const timer = window.setInterval(() => {
      const fresh = resolve(step.target);
      if (!fresh) return;
      marks.follow(pointTarget(fresh, value)); // the page may have replaced the element
      if (!finished && hasValue(fresh, value)) {
        finished = true;
        button?.remove();
        if (status) status.textContent = `Done: ${value}`;
        status?.classList.add("ok");
        if (next) next.textContent = "Next";
        advance();
      }
    }, POLL_MS);
    cleanups.push(() => clearInterval(timer));
  }

  function watchClick(found: Found, step: TourStep, last: boolean, d: Driver, advance: () => void, next?: HTMLButtonElement) {
    const nav = found.anchor.kind === "nav";
    if (found.anchor.value === "current") {
      note(d, "You are already here.");
      return;
    }
    const hidden = covered(found.el);
    note(
      d,
      hidden
        ? `It is behind another panel right now${nav ? ", so" : "."}`
        : nav
          ? "Click it, or"
          : "Click it when you are ready.",
    );
    const go = () => {
      if (nav) {
        navigated = true;
        later(() => d.destroy(), 150);
      } else advance();
    };
    // a button that starts work is never pressed for the person; moving to another screen is fine
    if (nav) action(d, "Take me there", () => resolve(step.target)?.el.click());
    if (next && nav && last) next.textContent = "Skip";
    const onClick = () => go();
    found.el.addEventListener("click", onClick, { once: true });
    cleanups.push(() => found.el.removeEventListener("click", onClick));
  }

  /** A line under the card's text. */
  function note(d: Driver, text: string, ok = false): HTMLElement | null {
    const pop = d.getState("popover")?.wrapper as HTMLElement | undefined;
    if (!pop) return null;
    let line = pop.querySelector<HTMLElement>(".guide-status");
    if (!line) {
      line = document.createElement("div");
      line.className = "guide-status";
      pop.querySelector(".driver-popover-description")?.after(line);
    }
    line.textContent = text;
    line.classList.toggle("ok", ok);
    return line;
  }

  /** A small button after the status line. */
  function action(d: Driver, label: string, run: () => void): HTMLButtonElement | null {
    const line = d.getState("popover")?.wrapper?.querySelector(".guide-status") as HTMLElement | undefined;
    if (!line) return null;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "guide-do";
    b.textContent = label;
    b.addEventListener("click", run);
    line.append(" ", b);
    return b;
  }

  tour = driver({
    steps,
    animate: true,
    overlayOpacity: 0.72,
    overlayClickBehavior: "none",
    stagePadding: 10,
    stageRadius: 10,
    popoverClass: "guide-popover",
    showProgress: true,
    progressText: "{{current}} of {{total}}",
    nextBtnText: "Next",
    prevBtnText: "Back",
    doneBtnText: "Done",
    closeBtnLabel: "Stop the tour",
    waitForElement: 1200,
    skipMissingElement: true,
    onDestroyed: (_el, _step, opts) => {
      const finishedAll = opts.reason === "done";
      finish(navigated ? "navigated" : finishedAll ? "done" : "closed");
    },
  });
  tour.drive();

  return {
    stop() {
      if (ended) return;
      tour?.destroy();
      finish("closed");
    },
  };
}
