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

export type Take = {
  id: string;
  number: number;
  seed: number;
  status: "queued" | "running" | "ok" | "failed";
  file: string | null;
  error: string | null;
  seconds: number | null;
  duration_s: number | null;
  caption: string;
  key: string;
  bpm: number | null;
  analysis: { notes?: string[]; key_check?: KeyCheck } | null;
  rating: "keep" | "discard" | null;
  created_at: string;
};

export type Song = {
  id: string;
  title: string;
  updated_at: string;
  brief: Brief;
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
