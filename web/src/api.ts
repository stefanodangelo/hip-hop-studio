import type { Brief, Meta, Preview, ProjectSummary, Song } from "./types";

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

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const api = {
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
  engineStop: () => call<Meta["engine"]>("/engine/stop", json("POST")),
  audioUrl: (id: string, takeId: string) => `/api/projects/${id}/takes/${takeId}/audio`,
  exportUrl: (id: string, takeId: string, format: string) =>
    `/api/projects/${id}/takes/${takeId}/export?format=${format}`,
};
