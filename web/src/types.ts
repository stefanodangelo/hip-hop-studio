export type SampleSpec = {
  mode: "none" | "upload" | "generate";
  file: string | null;
  description: string;
  practice_only: boolean;
  loop_start_s: number;
  loop_bars: 1 | 2 | 4 | 8;
  time: "normal" | "half" | "double";
  bpm_source: number | null;
  bpm: number | null;
  key: string | null;
  pitch: number;
  flip: "loop" | "chop" | "reverse";
  clean: "none" | "no_drums";
  detected_bpm: number | null;
  bpm_confidence: number;
  detected_key: string | null;
  key_confidence: number;
  duration_s: number;
  loops: Record<string, number>;
};

export type SamplePlan = {
  source_bpm: number;
  song_bpm: number;
  factor: number;
  bars_per_loop: number;
  stretch_pct: number;
  key: string;
  warnings: string[];
};

export type SampleState = {
  sample: SampleSpec;
  plan: SamplePlan | null;
  error: string | null;
  files: Asset[];
  generating: { pending: number; error: string | null };
  can_build: boolean;
  why: string;
  brief: Brief;
  preview_key: string | null;
};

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
  sample: SampleSpec;
  loop_bars: number;
  vocals: { layers: string[]; voice: string };
  harmony: { lock: boolean; progression: string | null };
  seed: number;
  takes: number;
  engine: string;
  notes: string;
};

export type KeyCheck = {
  key: string;
  wanted: string;
  verdict: "ok" | "drift" | "unsure";
  message: string;
  confidence: number;
  lane?: string;
  asked_score?: number;
  relative_score?: number;
  relative?: string;
};

export type Lane = "drums" | "music";
export type VocalLane = "lead" | "adlibs" | "vocalisms";
export type AnyLane = Lane | VocalLane | "sample" | `inst_${string}`;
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

export type Asset = { name: string; duration_s: number; kind: "tag" | "vocal" | "sample" | "song" };

export type ImportAnalysis = {
  bpm: number;
  bpm_confidence: number;
  first_beat_s: number;
  key: string;
  key_confidence: number;
  duration_s: number;
  bars: number;
  notes: string[];
};

export type VocalAnalysis = {
  status: "vocals" | "on_beat" | "layout" | "tempo" | "other";
  message: string;
  match_pct: number | null;
  from_bar: number | null;
  file_bpm: number;
  first_beat_s: number;
  dst_bar: number;
  file_bars: number;
  key: string | null;
  song_key: string;
  semitones: number;
  song_bpm: number;
};

export type VocalImportBody = {
  asset: string;
  mode: "song" | "vocals";
  lane: string;
  first_beat_s: number;
  file_bpm: number;
  src_bar: number;
  dst_bar: number;
  src_from: number | null;
  src_to: number | null;
  nudge_ms: number;
  gain_db: number;
  pitch: number;
  replace: boolean;
};

export type TakeSection = { id: string; kind: string; bars: number; name: string };

export type TakeEdit = {
  kind: "repaint" | "copy" | "vocal" | "clear" | "own_lead" | "instrument" | "move" | "beat_switch" | "rearrange" | "import_vocals";
  notes?: string[];
  switch?: { subgenre: string; bpm: number; key: string; feel: string };
  joins?: number[]; // rearrange: the first bar of each section that follows a new one
  smooth?: boolean; // rearrange: the engine repaints the bars around each join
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
  engine: string | null;
  bpm: number | null;
  analysis: { notes?: string[]; draft_notes?: string[]; key_check?: KeyCheck; key_check_b?: KeyCheck; sample?: { practice_only: boolean; file: string; bars_per_loop: number; song_bpm: number; key: string; warnings: string[] } } | null;
  kind: "sketch" | "song";
  bars: number | null;
  structure: { kind: string; bars: number }[] | null;
  /** The sections as they are in the audio; each keeps the id of the Arrange section it came from. */
  sections?: TakeSection[] | null;
  grid: { locked: boolean; est_bpm: number; drift_ms: number; confidence: number; notes: string[] } | null;
  split: { method: string; leftover_pct: number; vocal_fit_pct?: number; warnings?: string[] } | null;
  tempo_map: [number, number][] | null;
  muted?: string[];
  /** The lead lyrics this version was sung with, by section id (Studio "Generate vocals"). */
  lyrics?: Record<string, string> | null;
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
  /** "import": the song was started from an audio file. */
  source: "brief" | "import";
  import_file: string | null;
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
  /** How vocals are isolated: a dedicated model, ACE-Step extract, or not at all. */
  separation: { ready: boolean; method: "roformer" | "extract" | "none"; model: string; why: string };
  export_formats: string[];
  sample: {
    available: boolean;
    can_build: boolean;
    why: string;
    can_generate: boolean;
    flips: Opt[];
    times: Opt[];
    cleans: Opt[];
    loop_bars: number[];
    key_roots: string[];
  };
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
      job: "repaint" | "copy" | "event" | "lego" | "vocal" | "clear" | "instrument";
      layer: string;
      available: boolean;
      why: string;
    }[];
    max_region_bars: number;
    context_bars: number;
  };
  arrangement: {
    max_total_bars: number;
    events: { id: EventType; label: string; lanes: Lane[]; release: string; help: string; supported: boolean }[];
    section_kinds: Opt[];
    lanes: { id: Lane; label: string }[];
    templates: { id: string; label: string; arrangement: Arrangement }[];
    stop_lengths: number[];
  };
  engine: { name: string; ready: boolean; can_start: boolean; started_by_app: boolean };
  harmony: Record<"minor" | "major", { id: string; roman: string; dark: number; label: string }[]>;
  minimax: { ready: boolean; model: string; why: string; can_split_vocals: boolean };
};

export type SwitchBody = {
  bar: number;
  subgenre?: string;
  bpm?: number;
  feel?: string;
  key_root?: string;
  key_colour?: string;
  notes?: string;
  takes?: number;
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
