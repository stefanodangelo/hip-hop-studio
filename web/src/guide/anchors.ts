/**
 * What can be pointed at, read from the live page.
 *
 * Nothing here knows the app's controls. A control becomes an anchor in one of two ways:
 *  - it carries `data-guide-*` attributes (the shared Field, Head and Stepper components do), or
 *  - it is a primary button, or a form control with an accessible name.
 * Its kind, options and current value are read from the DOM, so a new control shows up by itself.
 *
 * data-guide-label    the name shown to the person and the model
 * data-guide-id       a stable id (else made from the label)
 * data-guide-purpose  what the app itself says the control does
 * data-guide-kind     nav | region | button, when it cannot be told from the markup
 * data-guide-value    "current" on a nav control for the screen being shown
 * data-guide-why      why the control is locked, when it is
 * data-guide-ignore   help's own UI: never an anchor
 */
import type { Anchor, AnchorKind, Option, UiSnapshot } from "./types";

export interface Found {
  anchor: Anchor;
  /** The element to highlight. */
  el: HTMLElement;
}

const MAX_ANCHORS = 300;
const IGNORE = "[data-guide-ignore], .driver-popover, .driver-overlay";

const clean = (s: string | null | undefined, n = 120) => (s ?? "").replace(/\s+/g, " ").trim().slice(0, n);

/** "Swing 40%" is the label "Swing" with its value attached. */
export const withoutValue = (label: string) =>
  clean(label.replace(/\s+-?\d[\d.,]*\s*(%|bpm|bars?|ms|s|db|semitones?|x)\s*$/i, ""));

export const slug = (s: string) =>
  s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60) || "item";

function visible(el: Element): boolean {
  if (el.closest(IGNORE)) return false;
  const h = el as HTMLElement;
  if (!(h.offsetWidth || h.offsetHeight || h.getClientRects().length)) return false;
  return getComputedStyle(h).visibility !== "hidden";
}

interface Control {
  kind: AnchorKind;
  /** The element that holds the value (or the group of option buttons). */
  node: HTMLElement;
  options: Option[];
  value: string | null;
  min: number | null;
  max: number | null;
  enabled: boolean;
  why: string;
}

const optionOf = (b: HTMLButtonElement, selected: boolean): Option => ({
  label: clean(b.textContent, 80) || clean(b.getAttribute("aria-label"), 80),
  selected,
  disabled: b.disabled,
});

/** What kind of control sits inside `root` (or is `root`), and what it says right now. */
export function readControl(root: HTMLElement): Control | null {
  const find = <T extends HTMLElement>(sel: string): T | null =>
    root.matches(sel) ? (root as T) : root.querySelector<T>(sel);
  const done = (c: Omit<Control, "why"> & { why?: string }): Control => ({
    why: clean(c.why || c.node.getAttribute("title") || root.getAttribute("title") || root.dataset.guideWhy, 300),
    ...c,
  });

  const group = find<HTMLElement>('[role="radiogroup"]');
  if (group) {
    const buttons = [...group.querySelectorAll<HTMLButtonElement>('[role="radio"]')];
    const options = buttons.map((b) => optionOf(b, b.getAttribute("aria-checked") === "true"));
    return done({
      kind: "choice",
      node: group,
      options,
      value: options.find((o) => o.selected)?.label ?? null,
      min: null,
      max: null,
      enabled: options.some((o) => !o.disabled),
    });
  }
  const select = find<HTMLSelectElement>("select");
  if (select) {
    const options = [...select.options].map((o) => ({
      label: clean(o.textContent, 80),
      selected: o.selected,
      disabled: o.disabled,
    }));
    return done({
      kind: "select",
      node: select,
      options,
      value: options.find((o) => o.selected)?.label ?? null,
      min: null,
      max: null,
      enabled: !select.disabled,
    });
  }
  const box = find<HTMLInputElement>('input[type="checkbox"]');
  if (box)
    return done({
      kind: "toggle",
      node: box,
      options: [],
      value: box.checked ? "on" : "off",
      min: null,
      max: null,
      enabled: !box.disabled,
    });
  const range = find<HTMLInputElement>('input[type="range"]');
  const num = range ?? find<HTMLInputElement>('input[type="number"]');
  if (num)
    return done({
      kind: range ? "slider" : "number",
      node: num,
      options: [],
      value: num.value,
      min: num.min !== "" ? Number(num.min) : null,
      max: num.max !== "" ? Number(num.max) : null,
      enabled: !num.disabled,
    });
  const pressed = [...root.querySelectorAll<HTMLButtonElement>("button[aria-pressed]")];
  if (pressed.length) {
    const options = pressed.map((b) => optionOf(b, b.getAttribute("aria-pressed") === "true"));
    return done({
      kind: "multi",
      node: pressed[0].parentElement ?? root,
      options,
      value: options.filter((o) => o.selected).map((o) => o.label).join(", ") || null,
      min: null,
      max: null,
      enabled: options.some((o) => !o.disabled),
    });
  }
  const text = find<HTMLInputElement | HTMLTextAreaElement>('textarea, input:not([type]), input[type="text"], input[type="search"]');
  if (text)
    return done({
      kind: "text",
      node: text,
      options: [],
      value: clean(text.value),
      min: null,
      max: null,
      enabled: !text.disabled && !(text as HTMLInputElement).readOnly,
    });
  return null;
}

const sectionOf = (el: Element) => clean(el.closest("section")?.querySelector(".head h3, h2, h3")?.textContent, 120);

function labelFor(el: HTMLElement): string {
  const aria = el.getAttribute("aria-label");
  if (aria) return withoutValue(aria);
  const wrap = el.closest("label");
  if (wrap) return withoutValue(wrap.textContent ?? "");
  if (el.id) return withoutValue(document.querySelector(`label[for="${CSS.escape(el.id)}"]`)?.textContent ?? "");
  return "";
}

const CONTROLS = 'input:not([type="hidden"]), select, textarea, [role="radiogroup"]';

/** Everything on screen that a tour can point at, in page order. */
export function collect(root: ParentNode = document): Found[] {
  const out: Found[] = [];
  const used = new Map<string, number>();
  const taken = new Set<Element>();
  const uniq = (id: string) => {
    const n = used.get(id) ?? 0;
    used.set(id, n + 1);
    return n ? `${id}-${n + 1}` : id;
  };
  const push = (el: HTMLElement, hold: HTMLElement, a: Partial<Anchor> & { label: string; kind: AnchorKind; id: string }) => {
    taken.add(el);
    taken.add(hold);
    out.push({
      el: hold,
      anchor: {
        purpose: "",
        section: sectionOf(el),
        options: [],
        value: null,
        min: null,
        max: null,
        enabled: true,
        disabled_reason: "",
        ...a,
        id: uniq(a.id),
      },
    });
  };

  // 1. things that say what they are
  for (const el of root.querySelectorAll<HTMLElement>("[data-guide-label]")) {
    if (!visible(el)) continue;
    const label = withoutValue(el.dataset.guideLabel ?? "");
    if (!label) continue;
    const id = el.dataset.guideId || slug(label);
    const purpose = clean(el.dataset.guidePurpose, 800);
    const asked = el.dataset.guideKind as AnchorKind | undefined;
    if (asked === "region") {
      push(el, el.closest<HTMLElement>("section") ?? el, { id, label, kind: "region", purpose });
    } else if (asked === "nav" || asked === "button") {
      push(el, el, {
        id,
        label,
        kind: asked,
        purpose,
        value: el.dataset.guideValue ?? null,
        enabled: !(el as HTMLButtonElement).disabled,
        disabled_reason: clean(el.dataset.guideWhy, 300),
      });
    } else {
      const c = readControl(el);
      if (c)
        push(el, el, {
          id,
          label,
          kind: c.kind,
          purpose,
          options: c.options,
          value: c.value,
          min: c.min,
          max: c.max,
          enabled: c.enabled,
          disabled_reason: c.enabled ? "" : c.why,
        });
      else push(el, el, { id, label, kind: "region", purpose });
    }
  }
  const covered = (el: Element) => [...taken].some((t) => t.contains(el));

  // 2. primary buttons: the actions that matter on a screen
  for (const b of root.querySelectorAll<HTMLButtonElement>("button.primary")) {
    if (!visible(b) || covered(b)) continue;
    const label = withoutValue(b.textContent ?? "") || withoutValue(b.getAttribute("aria-label") ?? "");
    if (!label) continue;
    push(b, b, {
      id: slug(label),
      label,
      kind: "button",
      purpose: clean(b.title, 300),
      enabled: !b.disabled,
      disabled_reason: b.disabled ? clean(b.title, 300) : "",
    });
  }

  // 3. form controls that have a name of their own
  for (const el of root.querySelectorAll<HTMLElement>(CONTROLS)) {
    if (!visible(el) || covered(el)) continue;
    const label = labelFor(el);
    if (!label) continue;
    const c = readControl(el);
    if (!c) continue;
    push(el, el, {
      id: slug(label),
      label,
      kind: c.kind,
      options: c.options,
      value: c.value,
      min: c.min,
      max: c.max,
      enabled: c.enabled,
      disabled_reason: c.enabled ? "" : c.why,
    });
  }
  return out.slice(0, MAX_ANCHORS);
}

export function snapshot(screen: { id: string; label: string }, facts: string[]): UiSnapshot {
  return {
    screen: screen.id,
    screen_label: screen.label,
    facts: facts.slice(0, 12),
    anchors: collect().map((f) => f.anchor),
  };
}

export function resolve(id: string): Found | undefined {
  return collect().find((f) => f.anchor.id === id);
}

// ---- acting on a control ---------------------------------------------------------------------

const same = (a: string | null | undefined, b: string | null | undefined) =>
  clean(a).toLocaleLowerCase() === clean(b).toLocaleLowerCase();

/** The button or element to circle for a step: the option itself, not the whole field. */
export function pointTarget(found: Found, value: string | null): HTMLElement {
  const { kind } = found.anchor;
  if (kind === "choice" || kind === "multi") {
    const buttons = found.el.querySelectorAll<HTMLButtonElement>('[role="radio"], button[aria-pressed]');
    for (const b of buttons) if (same(b.textContent, value)) return b;
  }
  if (kind === "select" || kind === "slider" || kind === "number" || kind === "text" || kind === "toggle") {
    const c = readControl(found.el);
    if (c) return c.node;
  }
  return found.el;
}

/** True once the control shows `value`. */
export function hasValue(found: Found, value: string | null): boolean {
  const c = readControl(found.el);
  if (!c || value === null) return false;
  if (c.kind === "choice" || c.kind === "select" || c.kind === "multi")
    return c.options.some((o) => o.selected && same(o.label, value));
  if (c.kind === "slider" || c.kind === "number") return Number(c.value) === Number(value);
  return same(c.value, value);
}

// React tracks an input's value itself, so a plain `el.value = x` goes unnoticed. The native
// setter plus a real event is what a person typing would cause.
function setNative(el: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement, value: string, event: string) {
  const proto = Object.getPrototypeOf(el) as object;
  Object.getOwnPropertyDescriptor(proto, "value")?.set?.call(el, value);
  el.dispatchEvent(new Event(event, { bubbles: true }));
}

/** Do what a person would do to give the control `value`. Returns false when it cannot. */
export function setValue(found: Found, value: string): boolean {
  const c = readControl(found.el);
  if (!c || !c.enabled) return false;
  if (c.kind === "choice" || c.kind === "multi") {
    const button = [...found.el.querySelectorAll<HTMLButtonElement>('[role="radio"], button[aria-pressed]')].find(
      (b) => same(b.textContent, value),
    );
    if (!button || button.disabled) return false;
    if (!c.options.some((o) => o.selected && same(o.label, value))) button.click();
    return true;
  }
  if (c.kind === "select") {
    const select = c.node as HTMLSelectElement;
    const option = [...select.options].find((o) => same(o.textContent, value));
    if (!option || option.disabled) return false;
    setNative(select, option.value, "change");
    return true;
  }
  if (c.kind === "toggle") {
    const box = c.node as HTMLInputElement;
    const want = value.toLowerCase() === "on";
    if (box.checked !== want) box.click();
    return true;
  }
  if (c.kind === "slider" || c.kind === "number") {
    const n = Number(value);
    if (!Number.isFinite(n)) return false;
    setNative(c.node as HTMLInputElement, String(n), "input");
    return true;
  }
  if (c.kind === "text") {
    setNative(c.node as HTMLInputElement, value, "input");
    return true;
  }
  return false;
}
