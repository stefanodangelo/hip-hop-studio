import type {
  Arrangement,
  Asset,
  Brief,
  ImportAnalysis,
  Meta,
  Preview,
  ProjectSummary,
  SampleState,
  Song,
  SwitchBody,
  TakeSection,
  VocalAnalysis,
  VocalImportBody,
} from "./types";
import type { AskBody, AskResponse, HelpStatus } from "./guide/types";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep the status text */
    }
    throw new Error(detail);
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

async function send<T>(path: string, form: FormData): Promise<T> {
  const res = await fetch(`/api${path}`, { method: "POST", body: form });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : res.statusText);
  return body as T;
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const api = {
  helpStatus: () => call<HelpStatus>("/help/status"),
  helpAsk: (body: AskBody, signal?: AbortSignal) =>
    call<AskResponse>("/help/ask", { ...json("POST", body), signal }),
  meta: () => call<Meta>("/meta"),
  preview: (brief: Brief) => call<Preview>("/preview", json("POST", brief)),
  list: () => call<ProjectSummary[]>("/projects"),
  create: (title: string, subgenre: string) =>
    call<Song>("/projects", json("POST", { title, subgenre })),
  get: (id: string) => call<Song>(`/projects/${id}`),
  saveBrief: (id: string, brief: Brief) => call<Song>(`/projects/${id}/brief`, json("PUT", brief)),
  rename: (id: string, title: string) => call<Song>(`/projects/${id}`, json("PATCH", { title })),
  remove: (id: string) => call<void>(`/projects/${id}`, json("DELETE")),
  generate: (id: string, takes: number) =>
    call<Song>(`/projects/${id}/generate`, json("POST", { takes })),
  rate: (id: string, takeId: string, rating: "keep" | "discard" | null) =>
    call<Song>(`/projects/${id}/takes/${takeId}/rating`, json("POST", { rating })),
  deleteTake: (id: string, takeId: string) =>
    call<Song>(`/projects/${id}/takes/${takeId}`, json("DELETE")),
  saveArrangement: (id: string, arrangement: Arrangement) =>
    call<Song>(`/projects/${id}/arrangement`, json("PUT", arrangement)),
  generateSong: (id: string, takes: number) =>
    call<Song>(`/projects/${id}/generate-song`, json("POST", { takes })),
  assets: (id: string) => call<Asset[]>(`/projects/${id}/assets`),
  uploadAsset: (id: string, file: File, kind: Asset["kind"] = "tag") => {
    const form = new FormData();
    form.append("file", file);
    return send<Asset>(`/projects/${id}/assets?kind=${kind}`, form);
  },
  newImport: (file: File, title: string, subgenre: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("title", title);
    form.append("subgenre", subgenre);
    return send<{ song: Song; file: string }>("/imports", form);
  },
  importAnalysis: (id: string, file: string, bpm?: number) =>
    call<ImportAnalysis>(
      `/projects/${id}/import/analysis?file=${encodeURIComponent(file)}${bpm ? `&bpm=${bpm}` : ""}`,
    ),
  importPreviewUrl: (id: string, file: string, bpm: number, firstBeat: number) =>
    `/api/projects/${id}/import/preview?file=${encodeURIComponent(file)}&bpm=${bpm}&first_beat_s=${firstBeat}`,
  runImport: (id: string, body: { file: string; bpm: number; first_beat_s: number }) =>
    call<Song>(`/projects/${id}/import`, json("POST", body)),
  analyseVocals: (id: string, takeId: string, body: { asset: string; mode: "song" | "vocals" }) =>
    call<VocalAnalysis>(`/projects/${id}/takes/${takeId}/vocals/import/analyse`, json("POST", body)),
  importVocals: (id: string, takeId: string, body: VocalImportBody) =>
    call<Song>(`/projects/${id}/takes/${takeId}/vocals/import`, json("POST", body)),
  edit: (
    id: string,
    takeId: string,
    body: {
      preset: string;
      prompt: string;
      start_bar: number;
      end_bar: number;
      lanes: string[];
      count: number;
    },
  ) => call<Song>(`/projects/${id}/takes/${takeId}/edit`, json("POST", body)),
  copy: (
    id: string,
    takeId: string,
    body: { source_start: number; target_start: number; bars: number; lanes: string[] },
  ) => call<Song>(`/projects/${id}/takes/${takeId}/copy`, json("POST", body)),
  makeVocals: (
    id: string,
    takeId: string,
    body: { layer?: string; preset?: string; start_bar?: number; end_bar?: number; count?: number; lyrics?: Record<string, string> },
  ) => call<Song>(`/projects/${id}/takes/${takeId}/vocals`, json("POST", body)),
  clearVocals: (
    id: string,
    takeId: string,
    body: { layer: string; start_bar: number; end_bar: number },
  ) => call<Song>(`/projects/${id}/takes/${takeId}/vocals/clear`, json("POST", body)),
  moveVocals: (
    id: string,
    takeId: string,
    body: { from_lane: string; to_lane: string; start_bar: number; end_bar: number },
  ) => call<Song>(`/projects/${id}/takes/${takeId}/vocals/move`, json("POST", body)),
  splitVocals: (id: string, takeId: string) => call<Song>(`/projects/${id}/takes/${takeId}/vocals/split`, json("POST", {})),
  peaks: (id: string, takeId: string, n = 800) =>
    call<import("./daw").Peaks>(`/projects/${id}/takes/${takeId}/peaks?n=${n}`),
  setVocalsOn: (id: string, takeId: string, on: boolean) =>
    call<Song>(`/projects/${id}/takes/${takeId}/vocals/on`, json("PUT", { on })),
  beatSwitch: (id: string, takeId: string, body: SwitchBody) =>
    call<Song>(`/projects/${id}/takes/${takeId}/beat-switch`, json("POST", body)),
  ownLead: (
    id: string,
    takeId: string,
    body: { asset: string; start_bar: number; gain_db: number },
  ) => call<Song>(`/projects/${id}/takes/${takeId}/own-lead`, json("POST", body)),
  sample: (id: string) => call<SampleState>(`/projects/${id}/sample`),
  sampleSelect: (id: string, file: string) =>
    call<SampleState>(`/projects/${id}/sample/select`, json("POST", { file })),
  sampleConfig: (id: string, patch: Record<string, unknown>) =>
    call<SampleState>(`/projects/${id}/sample/config`, json("POST", patch)),
  sampleGenerate: (id: string, description: string, count: number) =>
    call<SampleState>(`/projects/${id}/sample/generate`, json("POST", { description, count })),
  sampleClear: (id: string) => call<SampleState>(`/projects/${id}/sample/clear`, json("POST")),
  samplePreviewUrl: (id: string, v: string) => `/api/projects/${id}/sample/preview?v=${v}`,
  addInstrument: (
    id: string,
    takeId: string,
    body: { instrument: string; start_bar: number; end_bar: number; count: number },
  ) => call<Song>(`/projects/${id}/takes/${takeId}/instrument`, json("POST", body)),
  setSections: (id: string, takeId: string, sections: TakeSection[]) =>
    call<Song>(`/projects/${id}/takes/${takeId}/sections`, json("PUT", { sections })),
  rearrange: (id: string, takeId: string, body: { order: number[]; smooth: boolean; fresh?: number[] }) =>
    call<Song>(`/projects/${id}/takes/${takeId}/rearrange`, json("POST", body)),
  stemsUrl: (id: string, takeId: string) => `/api/projects/${id}/takes/${takeId}/stems`,
  engineStop: () => call<Meta["engine"]>("/engine/stop", json("POST")),
  audioUrl: (id: string, takeId: string, v = "") =>
    `/api/projects/${id}/takes/${takeId}/audio${v ? `?v=${v}` : ""}`,
  exportUrl: (id: string, takeId: string, format: string) =>
    `/api/projects/${id}/takes/${takeId}/export?format=${format}`,
};
