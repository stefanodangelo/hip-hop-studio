export type Brief = {
  subgenre: string;
  bpm: number;
  feel: string;
  swing: number;
  key_colour: string;
  key_root: string | null;
  backbeat: string;
  hats: string[];
  bass808: string[];
  instruments: string[];
  lead: string | null;
  sample: { mode: string; file: string | null; description: string; practice_only: boolean };
  loop_bars: number;
  vocals: { layers: string[]; voice: string };
  seed: number;
  takes: number;
  engine: string;
  notes: string;
};

export type KeyCheck = {
  key: string;
  wanted: string;
  verdict: "ok" | "drift";
  message: string;
  confidence: number;
};

export type Lane = "drums" | "music";
export type VocalLane = "lead" | "adlibs" | "vocalisms";
export type AnyLane = Lane | VocalLane;
export type EventType =
  | "beat_stop"
  | "drop_out"
  | "only_808"
  | "filter"
  | "riser"
  | "producer_tag"
  | "hat_roll"
  | "beat_switch";

export type SectionVocals = {
  lead: { on: boolean; lyrics: string; delivery: string; same_as: string | null };
  adlibs: { on: boolean; cue: string; density: string; delivery: string; same_as: string | null };
  vocalisms: { on: boolean; kind: string; delivery: string; same_as: string | null };
};

export type Section = { id: string; kind: string; bars: number; name: string; vocals: SectionVocals };

export type ArrEvent = {
  id: string;
  type: EventType;
  bar: number;
  beat: number;
  length_beats: number | null;
  length_bars: number | null;
  direction: "in" | "out" | null;
  cutoff_hz: number;
  keep_808: boolean;
  riser_kind: "riser" | "reverse_cymbal";
  stems: Lane[];
  asset: string | null;
  gain_db: number;
};

export type Arrangement = { sections: Section[]; events: ArrEvent[]; levels: Partial<Record<AnyLane, number>> };

export type Asset = { name: string; duration_s: number; kind: "tag" | "vocal" };

export type TakeEdit = {
  kind: "repaint" | "copy" | "vocal" | "clear" | "own_lead";
  preset: string;
  label: string;
  start_bar: number;
  end_bar: number;
  lanes: AnyLane[];
  prompt: string;
  removed: string[];
  steps_total?: number;
  steps_done?: number;
  failed?: { step: string; error: string }[];
  shift_ms?: number;
  gain_db?: number;
  timing_match?: number;
  length_note?: string;
  source_start?: number;
  source_end?: number;
};

export type Take = {
  id: string;
  number: number;
  seed: number;
  status: "queued" | "running" | "processing" | "ok" | "failed";
  file: string | null;
  error: string | null;
  seconds: number | null;
  duration_s: number | null;
  caption: string;
  key: string;
  bpm: number | null;
  analysis: { notes?: string[]; key_check?: KeyCheck } | null;
  kind: "sketch" | "song";
  bars: number | null;
  structure: { kind: string; bars: number }[] | null;
  grid: { locked: boolean; est_bpm: number; drift_ms: number; confidence: number; notes: string[] } | null;
  split: { method: string; leftover_pct: number } | null;
  lanes: Record<string, string> | null;
  parent: string | null;
  edit: TakeEdit | null;
  rating: "keep" | "discard" | null;
  created_at: string;
};

export type Song = {
  id: string;
  title: string;
  updated_at: string;
  brief: Brief;
  arrangement: Arrangement;
  takes: Take[];
};

export type ProjectSummary = {
  id: string;
  title: string;
  subgenre: string;
  updated_at: string;
  takes: number;
  takes_ok: number;
  kept: number;
};

export type Opt = { id: string; label: string };

export type Meta = {
  release: string;
  features: Record<string, boolean>;
  available_from: Record<string, string>;
  sketch_bars: number;
  max_instruments: number;
  subgenres: Opt[];
  instrument_groups: string[];
  instruments: { id: string; label: string; group: string }[];
  options: Record<"feel" | "key_colour" | "backbeat" | "hats" | "bass808", Opt[]>;
  key_roots: string[];
  presets: Record<string, Brief>;
  export_formats: string[];
  vocals: {
    available: boolean;
    why: string;
    path: string;
    voices: { id: string; label: string; phrase: string }[];
    default_voice: string;
    layers: Opt[];
    lead_delivery: Opt[];
    adlib_density: Opt[];
    adlib_delivery: Opt[];
    vocalism_kind: Opt[];
    vocalism_delivery: Opt[];
    max_bars: number;
  };
  studio: {
    presets: {
      id: string;
      label: string;
      help: string;
      lanes: AnyLane[];
      region: "selection" | "last_bar" | "bar_before" | "to_section_end";
      job: "repaint" | "copy" | "event" | "lego" | "vocal" | "clear";
      layer: string;
      available: boolean;
      why: string;
    }[];
    max_region_bars: number;
    context_bars: number;
  };
  arrangement: {
    events: { id: EventType; label: string; lanes: Lane[]; release: string; help: string; supported: boolean }[];
    section_kinds: Opt[];
    lanes: { id: Lane; label: string }[];
    templates: { id: string; label: string; arrangement: Arrangement }[];
    stop_lengths: number[];
  };
  engine: { name: string; ready: boolean; can_start: boolean; started_by_app: boolean };
};

export type Preview = {
  caption: string;
  lyrics: string;
  bpm: number;
  key: string;
  duration_s: number;
  removed: string[];
  unsupported: string[];
};
