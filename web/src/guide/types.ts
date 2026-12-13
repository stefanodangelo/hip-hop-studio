/** What the browser and the help service say to each other. Mirrors src/hiphop_studio/guide/models.py. */

export type AnchorKind =
  | "button"
  | "nav"
  | "choice"
  | "multi"
  | "select"
  | "toggle"
  | "slider"
  | "number"
  | "text"
  | "region"
  | "other";

export interface Option {
  label: string;
  selected: boolean;
  disabled: boolean;
}

/** One thing on the screen that a tour can point at. */
export interface Anchor {
  id: string;
  label: string;
  kind: AnchorKind;
  purpose: string;
  section: string;
  options: Option[];
  value: string | null;
  min: number | null;
  max: number | null;
  enabled: boolean;
  disabled_reason: string;
}

export interface UiSnapshot {
  screen: string;
  screen_label: string;
  facts: string[];
  anchors: Anchor[];
}

export interface Continuation {
  goal: string;
  done: string[];
}

export interface AskBody {
  question: string;
  ui: UiSnapshot;
  continuation?: Continuation | null;
}

export type Action = "look" | "click" | "choose" | "set";
export type Shape = "circle" | "box" | "arrow";

export interface TourStep {
  target: string;
  action: Action;
  value: string | null;
  shape: Shape;
  title: string;
  body: string;
  already: boolean;
  locked: boolean;
}

export interface Source {
  chunk: string;
  title: string;
  heading: string;
  url: string | null;
}

export interface AskResponse {
  mode: "tour" | "answer" | "search" | "not_covered";
  answer: string;
  tour: TourStep[];
  sources: Source[];
  notes: string[];
  continues_on: string | null;
  model: string | null;
  ms: number;
}

export interface HelpStatus {
  enabled: boolean;
  wiki: { dir: string; pages: number; chunks: number };
  llm: {
    provider: string;
    model: string;
    device: string;
    reachable: boolean;
    model_present: boolean | null;
    detail: string;
  } | null;
}
