import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import { barStartS } from "./tempo";
import type { Meta } from "./types";

/** One colour per track, the same everywhere. */
export const LANE_COLOR: Record<string, string> = {
  drums: "#f2a93b",
  music: "#5ec4b6",
  sample: "#b79cff",
  lead: "#f28a8a",
  adlibs: "#7aa7ff",
  vocalisms: "#e58ad6",
};
const INST_COLORS = ["#7fd18b", "#c9d36b", "#6bc4e0", "#d9a46b"];
export const laneColor = (id: string) => {
  if (LANE_COLOR[id]) return LANE_COLOR[id];
  let h = 0;
  for (const c of id) h = (h * 31 + c.charCodeAt(0)) | 0;
  return INST_COLORS[Math.abs(h) % INST_COLORS.length];
};

export const laneName = (id: string, meta: Meta) =>
  meta.vocals.layers.find((l) => l.id === id)?.label ??
  meta.arrangement.lanes.find((l) => l.id === id)?.label ??
  (id === "sample" ? "Sample" : meta.instruments.find((i) => `inst_${i.id}` === id)?.label ?? id);

const ICONS = {
  play: "M7 4.5v15l12-7.5z",
  pause: "M6.5 4.5h4v15h-4zM13.5 4.5h4v15h-4z",
  prev: "M5 5h2.5v14H5zM19 5v14L8.5 12z",
  next: "M16.5 5H19v14h-2.5zM5 5v14l10.5-7z",
  back: "M12 6v12L3.5 12zM20.5 6v12L12 12z",
  fwd: "M12 6v12l8.5-6zM3.5 6v12L12 12z",
};
const STROKES = {
  loop: "M17 2l4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3",
  undo: "M9 14L4 9l5-5M4 9h11a5 5 0 0 1 0 10h-4",
  history: "M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2",
  zoomIn: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.3-4.3M11 8v6M8 11h6",
  zoomOut: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.3-4.3M8 11h6",
  target: "M12 3v4M12 17v4M3 12h4M17 12h4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
  plus: "M12 5v14M5 12h14",
  songs: "M9 18V5l12-2v13M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM21 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
  upload: "M12 16V4M7 9l5-5 5 5M5 20h14",
  down: "M12 4v11M7 11l5 5 5-5M5 20h14",
  send: "M4 12l16-8-6 16-3-7z",
  wand: "M5 19L19 5M14 4v3M18 8h3M6 4v2M4 6h4",
  chev: "M9 6l6 6-6 6",
  chevDown: "M6 9l6 6 6-6",
  check: "M5 12l5 5 9-10",
  lock: "M7 11V8a5 5 0 0 1 10 0v3M6 11h12v9H6z",
  x: "M6 6l12 12M18 6L6 18",
  wave: "M3 12h2M7 7v10M11 4v16M15 8v8M19 10v4",
  bolt: "M13 3L5 14h6l-1 7 8-11h-6z",
  text: "M4 6h16M4 12h10M4 18h14",
};
export type IconName = keyof typeof ICONS | keyof typeof STROKES;

/** Icons drawn as SVG so they look the same on every system. */
export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  if (name in ICONS)
    return (
      <svg viewBox="0 0 24 24" width={size} height={size} aria-hidden focusable="false">
        <path d={ICONS[name as keyof typeof ICONS]} fill="currentColor" />
      </svg>
    );
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      aria-hidden
      focusable="false"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.9}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={STROKES[name as keyof typeof STROKES]} />
    </svg>
  );
}

export type Peaks = { n: number; duration_s: number | null; mix: number[] | null; lanes: Record<string, number[]> };
const peakCache = new Map<string, Peaks>();
const peakWait = new Map<string, Promise<Peaks>>();

/** Waveform outlines of a finished take. A take's files never change, so they are fetched once. */
export function usePeaks(songId: string, takeId: string | null | undefined, ready = true): Peaks | null {
  const key = takeId ? `${songId}/${takeId}` : "";
  const [got, setGot] = useState<Peaks | null>(() => (key ? peakCache.get(key) ?? null : null));
  useEffect(() => {
    if (!key || !takeId || !ready) {
      setGot(null);
      return;
    }
    const hit = peakCache.get(key);
    if (hit) {
      setGot(hit);
      return;
    }
    let live = true;
    let wait = peakWait.get(key);
    if (!wait) {
      wait = api.peaks(songId, takeId).then((p) => {
        peakCache.set(key, p);
        peakWait.delete(key);
        return p;
      });
      wait.catch(() => peakWait.delete(key));
      peakWait.set(key, wait);
    }
    wait.then((p) => live && setGot(p), () => live && setGot(null));
    return () => {
      live = false;
    };
  }, [key, songId, takeId, ready]);
  return got;
}

/** A waveform: values 0 to 1, drawn as bars from the middle. `from`/`to` pick a slice (0 to 1). */
export function Wave({ values, color, from = 0, to = 1, className = "" }: { values: number[] | null | undefined; color: string; from?: number; to?: number; className?: string }) {
  if (!values || values.length === 0) return null;
  const a = Math.max(0, Math.floor(from * values.length));
  const b = Math.min(values.length, Math.max(a + 1, Math.ceil(to * values.length)));
  const slice = values.slice(a, b);
  const top = Math.max(0.05, ...values);
  let d = "";
  slice.forEach((v, i) => {
    const h = Math.max(0.6, Math.sqrt(v / top) * 48);
    d += `M${i + 0.5} ${(50 - h).toFixed(1)}V${(50 + h).toFixed(1)}`;
  });
  return (
    <svg className={`wave ${className}`} viewBox={`0 0 ${slice.length} 100`} preserveAspectRatio="none" aria-hidden focusable="false">
      <path d={d} stroke={color} strokeWidth={0.7} vectorEffect="non-scaling-stroke" fill="none" />
    </svg>
  );
}

/** Where bar b starts as a fraction of the audio, for slicing peaks. */
export function barFrac(map: [number, number][] | null | undefined, bpm: number, bar: number, duration: number | null | undefined) {
  if (!duration) return 0;
  return Math.max(0, Math.min(1, barStartS(map, bpm, bar) / duration));
}

/** How wide the track headers are: narrower on a phone. */
export function useHeadWidth() {
  const q = "(max-width: 700px)";
  const [w, setW] = useState(() => (window.matchMedia?.(q).matches ? 96 : 184));
  useEffect(() => {
    const m = window.matchMedia?.(q);
    if (!m) return;
    const on = () => setW(m.matches ? 96 : 184);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return w;
}

/** The width of a bar: fitted to the space, unless zoomed. */
export function useBarWidth(total: number, gutter: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  const [zoom, setZoom] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  const fit = Math.max(14, Math.min(80, Math.floor((width - gutter - 8) / Math.max(1, total))));
  const barW = zoom ?? fit;
  return {
    ref,
    barW,
    zoomIn: () => setZoom(Math.min(160, Math.round(barW * 1.4))),
    zoomOut: () => setZoom(Math.max(8, Math.round(barW / 1.4))),
    fit: () => setZoom(null),
    fitted: zoom === null,
  };
}

/** A small menu that opens at the pointer, for right-clicks. */
export type MenuItem =
  | { kind: "head"; label: string }
  | { kind: "sep" }
  | { kind?: "item"; label: string; hint?: string; disabled?: boolean; on?: boolean; onSelect: () => void };

export function ContextMenu({ x, y, items, label, onClose }: { x: number; y: number; items: MenuItem[]; label: string; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ x, y });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    setPos({ x: Math.max(4, Math.min(x, window.innerWidth - r.width - 6)), y: Math.max(4, Math.min(y, window.innerHeight - r.height - 6)) });
    el.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();
  }, [x, y]);
  useEffect(() => {
    const down = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("mousedown", down, true);
    window.addEventListener("keydown", key, true);
    window.addEventListener("resize", onClose);
    return () => {
      window.removeEventListener("mousedown", down, true);
      window.removeEventListener("keydown", key, true);
      window.removeEventListener("resize", onClose);
    };
  }, [onClose]);
  const move = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const all = [...(ref.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? [])];
    const i = all.indexOf(document.activeElement as HTMLButtonElement);
    all[(i + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length]?.focus();
  };
  return (
    <div ref={ref} className="ctx" role="menu" aria-label={label} style={{ left: pos.x, top: pos.y }} onKeyDown={move}>
      {items.map((it, i) =>
        it.kind === "sep" ? (
          <div key={i} className="ctx-sep" role="separator" />
        ) : it.kind === "head" ? (
          <div key={i} className="ctx-head">
            {it.label}
          </div>
        ) : (
          <button
            key={i}
            type="button"
            role="menuitem"
            className={it.on ? "on" : ""}
            disabled={it.disabled}
            onClick={() => {
              onClose();
              it.onSelect();
            }}
          >
            <span>{it.label}</span>
            {it.hint && <kbd>{it.hint}</kbd>}
          </button>
        ),
      )}
    </div>
  );
}

/** A centred popup with its own buttons. Escape or the backdrop closes it. */
export function Dialog({ title, children, onClose, wide = false }: { title: string; children: ReactNode; onClose: () => void; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>("input, select, textarea, button:not(.dlg-x)")?.focus();
  }, []);
  return (
    <>
      <div className="scrim" onClick={onClose} aria-hidden />
      <div
        ref={ref}
        className={`dialog ${wide ? "wide" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onKeyDown={(e) => {
          if (e.key === "Escape") onClose();
          e.stopPropagation();
        }}
      >
        <div className="dlg-head">
          <h3>{title}</h3>
          <button type="button" className="dlg-x" aria-label="Close" onClick={onClose}>
            <Icon name="x" />
          </button>
        </div>
        <div className="dlg-body">{children}</div>
      </div>
    </>
  );
}
