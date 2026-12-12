import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import { makeEvent } from "./Arrangement";
import { Field, Head, Seg } from "./controls";
import { HELP } from "./help";
import { barAtS, barStartS } from "./tempo";
import type { AnyLane, ArrEvent, Arrangement as Arr, Asset, Meta, SwitchBody, Take, VocalLane } from "./types";

const laneName = (id: string, meta: Meta) =>
  meta.vocals.layers.find((l) => l.id === id)?.label ??
  (id === "sample" ? "Sample" : meta.instruments.find((i) => `inst_${i.id}` === id)?.label ?? id);

const BAR_W = 30;

const clock = (s: number) => {
  const t = Math.max(0, Math.floor(s));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
};

/** Small transport icons, drawn so they look the same on every system (no emoji fallback). */
function Icon({ name }: { name: "play" | "pause" | "prev" | "next" | "back" | "fwd" }) {
  const d = {
    play: "M7 4.5v15l12-7.5z",
    pause: "M6.5 4.5h4v15h-4zM13.5 4.5h4v15h-4z",
    prev: "M5 5h2.5v14H5zM19 5v14L8.5 12z",
    next: "M16.5 5H19v14h-2.5zM5 5v14l10.5-7z",
    back: "M12 6v12L3.5 12zM20.5 6v12L12 12z",
    fwd: "M12 6v12l8.5-6zM3.5 6v12L12 12z",
  }[name];
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden focusable="false">
      <path d={d} fill="currentColor" />
    </svg>
  );
}

type Preset = Meta["studio"]["presets"][number];

/** The same rules as the backend, so the screen can say which bars a preset will change. */
export function resolveRegion(
  preset: Preset,
  start: number,
  end: number,
  arrangement: Arr,
  total: number,
  maxBars: number,
): { start: number; end: number } | string {
  let r = { start, end };
  if (preset.region === "last_bar") r = { start: end, end };
  else if (preset.region === "bar_before") {
    if (start <= 1) return "There is no bar before bar 1 to put a fill in.";
    r = { start: start - 1, end: start - 1 };
  } else if (preset.region === "to_section_end") {
    let b = 1;
    let last = end;
    for (const s of arrangement.sections) {
      if (start >= b && start < b + s.bars) last = b + s.bars - 1;
      b += s.bars;
    }
    r = { start, end: Math.min(last, start + maxBars - 1) };
  }
  if (r.end > total) return `The song has ${total} bars.`;
  if (r.end - r.start + 1 > maxBars) return `Edit at most ${maxBars} bars at a time.`;
  return r;
}

const VOCALS: VocalLane[] = ["lead", "adlibs", "vocalisms"];
const vocalsMuted = (t: Take) => (t.muted ?? []).some((x) => VOCALS.includes(x as VocalLane));
const label = (t: Take) =>
  (t.edit ? `Take ${t.number} · ${t.edit.label}, bars ${t.edit.start_bar}–${t.edit.end_bar}` : `Take ${t.number} · original`) +
  (vocalsMuted(t) ? " · vocals muted" : "");

type PlayerProps = {
  songId: string;
  version: string;
  a: Take;
  b: Take;
  fromS: number;
  toS: number;
  /** Bumped by the song player when it starts, so only one thing plays at a time. */
  stop: number;
  onPlay: () => void;
};

/** Plays the selected bars of two versions in a loop and switches between them in place. */
function AbPlayer({ songId, version, a, b, fromS, toS, stop, onPlay }: PlayerProps) {
  const refA = useRef<HTMLAudioElement>(null);
  const refB = useRef<HTMLAudioElement>(null);
  const [side, setSide] = useState<"A" | "B">("B");
  const [playing, setPlaying] = useState(false);
  const [loop, setLoop] = useState(true);
  const cur = () => (side === "A" ? refA.current : refB.current);

  useEffect(() => {
    for (const el of [refA.current, refB.current]) {
      if (el) {
        el.pause();
        el.currentTime = fromS;
      }
    }
    setPlaying(false);
  }, [a.id, b.id, fromS, toS, version]);

  useEffect(() => {
    refA.current?.pause();
    refB.current?.pause();
    setPlaying(false);
  }, [stop]);

  const toggle = () => {
    const el = cur();
    if (!el) return;
    if (playing) {
      el.pause();
      setPlaying(false);
    } else {
      if (el.currentTime < fromS || el.currentTime >= toS) el.currentTime = fromS;
      onPlay();
      void el.play();
      setPlaying(true);
    }
  };
  const swap = (next: "A" | "B") => {
    const from = cur();
    const to = next === "A" ? refA.current : refB.current;
    if (!from || !to || next === side) return;
    to.currentTime = from.currentTime;
    from.pause();
    if (playing) void to.play();
    setSide(next);
  };
  const tick = (el: HTMLAudioElement, mine: "A" | "B") => {
    if (mine !== side) return;
    if (el.currentTime >= toS) {
      if (loop) {
        el.currentTime = fromS;
      } else {
        el.pause();
        setPlaying(false);
      }
    }
  };

  return (
    <div className="ab" role="group" aria-label="Compare versions">
      <audio ref={refA} preload="auto" src={api.audioUrl(songId, a.id, version)} onTimeUpdate={(e) => tick(e.currentTarget, "A")} />
      <audio ref={refB} preload="auto" src={api.audioUrl(songId, b.id, version)} onTimeUpdate={(e) => tick(e.currentTarget, "B")} />
      <button type="button" className="primary" onClick={toggle}>
        {playing ? "Pause" : "Play selection"}
      </button>
      <div className="seg" role="radiogroup" aria-label="Which version you hear">
        <button type="button" role="radio" aria-checked={side === "A"} className={side === "A" ? "on" : ""} onClick={() => swap("A")}>
          A · {a.edit ? `Take ${a.number}` : "Original"}
        </button>
        <button type="button" role="radio" aria-checked={side === "B"} className={side === "B" ? "on" : ""} onClick={() => swap("B")}>
          B · Take {b.number}
        </button>
      </div>
      <label className="muted small">
        <input type="checkbox" checked={loop} onChange={(e) => setLoop(e.target.checked)} /> Loop
      </label>
    </div>
  );
}

type Props = {
  songId: string;
  meta: Meta;
  takes: Take[];
  arrangement: Arr;
  bpm: number;
  version: string;
  busy: boolean;
  assets: Asset[];
  onUpload: (f: File) => Promise<void>;
  onSong: (takes: Take[]) => void;
  onArrangement: (a: Arr) => void;
  onRate: (takeId: string, r: "keep" | "discard" | null) => void;
  onDelete: (takeId: string) => void;
  onError: (e: unknown) => void;
};

export default function Studio(p: Props) {
  const { meta, arrangement } = p;
  const studio = meta.studio;
  const total = arrangement.sections.reduce((n, s) => n + s.bars, 0);
  const songTakes = useMemo(() => p.takes.filter((t) => t.kind === "song" && t.status === "ok" && t.lanes), [p.takes]);

  const [baseId, setBaseId] = useState<string | null>(null);
  const [start, setStart] = useState(1);
  const [end, setEnd] = useState(Math.min(8, Math.max(total, 1)));
  const [anchor, setAnchor] = useState<number | null>(null);
  const [snap, setSnap] = useState<"section" | "bar">("section");
  const [presetId, setPresetId] = useState("harder_drums");
  const [lanes, setLanes] = useState<AnyLane[]>(["drums"]);
  const [prompt, setPrompt] = useState("");
  const [count, setCount] = useState(2);
  const [copyFrom, setCopyFrom] = useState(1);
  const [note, setNote] = useState<string | null>(null);
  const [compareId, setCompareId] = useState<string | null>(null);
  const [instrument, setInstrument] = useState("strings_section");
  const [leadFile, setLeadFile] = useState("");
  const [leadBar, setLeadBar] = useState(1);
  const [leadDb, setLeadDb] = useState(0);
  const [sw, setSw] = useState<{ bar: number; subgenre: string; bpm: string; key_root: string; key_colour: string; notes: string }>({
    bar: 1, subgenre: "", bpm: "", key_root: "", key_colour: "", notes: "",
  });
  const [moveFrom, setMoveFrom] = useState<VocalLane>("adlibs");
  const [moveTo, setMoveTo] = useState<VocalLane>("vocalisms");
  const fileRef = useRef<HTMLInputElement>(null);
  // the song player pinned to the bottom of the screen: it plays the version being edited
  const audioRef = useRef<HTMLAudioElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const keysRef = useRef<(e: KeyboardEvent) => void>(() => undefined);
  const [playing, setPlaying] = useState(false);
  const [pos, setPos] = useState(0);
  const [dur, setDur] = useState(0);
  const [loopSel, setLoopSel] = useState(false);
  const [abStop, setAbStop] = useState(0);
  const posRef = useRef(0);
  posRef.current = pos;
  const loopRef = useRef<{ from: number; to: number } | null>(null);

  // follow the audio smoothly while it plays; timeupdate alone moves the playhead in jumps
  useEffect(() => {
    if (!playing) return;
    let id = 0;
    const step = () => {
      const el = audioRef.current;
      const loop = loopRef.current;
      if (el && loop && el.currentTime >= loop.to) el.currentTime = loop.from;
      if (el) setPos(el.currentTime);
      id = requestAnimationFrame(step);
    };
    id = requestAnimationFrame(step);
    return () => cancelAnimationFrame(id);
  }, [playing]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => keysRef.current(e);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // the version being edited stays put: new edits finishing must not become the default
  const original = [...songTakes].reverse().find((t) => !t.parent) ?? songTakes[songTakes.length - 1] ?? null;
  const base = songTakes.find((t) => t.id === baseId) ?? original;
  useEffect(() => {
    if (!baseId && original) setBaseId(original.id);
  }, [baseId, original]);
  const preset = studio.presets.find((x) => x.id === presetId) ?? studio.presets[0];

  // a new version to edit is a new file: stop, and pick up at the same place when it loads
  useEffect(() => {
    setPlaying(false);
  }, [base?.id, p.version]);

  // keep the playhead in view on a long song
  const headBar = Math.floor(barAtS(base?.tempo_map, p.bpm, pos) + 1e-6);
  useEffect(() => {
    const wrap = gridRef.current;
    if (!playing || !wrap) return;
    const x = (headBar - 1) * BAR_W;
    if (x < wrap.scrollLeft || x > wrap.scrollLeft + wrap.clientWidth - 86 - 3 * BAR_W) wrap.scrollLeft = Math.max(0, x - 2 * BAR_W);
  }, [headBar, playing]);

  useEffect(() => {
    if (preset.job === "clear") {
      const have = (["lead", "adlibs", "vocalisms"] as VocalLane[]).find((l) => base?.lanes?.[l]);
      setLanes([have ?? "lead"]);
    } else setLanes([...preset.lanes]);
    setNote(null);
  }, [preset.id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (end > total && total > 0) {
      setEnd(total);
      setStart((s) => Math.min(s, total));
    }
  }, [total, end]);

  const byId = useMemo(() => new Map(p.takes.map((t) => [t.id, t])), [p.takes]);
  const history = useMemo(() => {
    const chain: Take[] = [];
    let t: Take | undefined = base ?? undefined;
    while (t && chain.length < 50) {
      chain.unshift(t);
      t = t.parent ? byId.get(t.parent) : undefined;
    }
    return chain;
  }, [base, byId]);
  const candidates = useMemo(
    () => p.takes.filter((t) => base && t.parent === base.id && !(t.rating === "discard")).reverse(),
    [p.takes, base],
  );
  const compare = candidates.find((t) => t.id === compareId && t.status === "ok") ?? candidates.find((t) => t.status === "ok") ?? null;

  const sectionAt = (bar: number) => {
    let b = 1;
    for (const s of arrangement.sections) {
      if (bar < b + s.bars) return { first: b, last: b + s.bars - 1 };
      b += s.bars;
    }
    return { first: 1, last: total };
  };
  const pick = (bar: number) => {
    if (snap === "section") {
      const s = sectionAt(bar);
      setStart(s.first);
      setEnd(s.last);
      setAnchor(null);
    } else if (anchor === null) {
      setStart(bar);
      setEnd(bar);
      setAnchor(bar);
    } else {
      setStart(Math.min(anchor, bar));
      setEnd(Math.max(anchor, bar));
      setAnchor(null);
    }
  };

  const region = resolveRegion(preset, start, end, arrangement, total, studio.max_region_bars);
  const regionText =
    typeof region === "string"
      ? region
      : region.start === region.end
        ? `bar ${region.start}`
        : `bars ${region.start}–${region.end}`;
  const shown = typeof region === "string" ? { start, end } : region;
  const fromS = barStartS(base?.tempo_map, p.bpm, Math.max(1, shown.start - studio.context_bars));
  const toS = barStartS(base?.tempo_map, p.bpm, Math.min(total, shown.end + studio.context_bars) + 1);

  const toggleLane = (l: AnyLane) =>
    setLanes((cur) => (cur.includes(l) ? (cur.length > 1 ? cur.filter((x) => x !== l) : cur) : [...cur, l]));

  const apply = async () => {
    if (!base || typeof region === "string") return;
    setNote(null);
    try {
      if (preset.job === "copy") {
        const s = await api.copy(p.songId, base.id, {
          source_start: copyFrom,
          target_start: start,
          bars: end - start + 1,
          lanes,
        });
        p.onSong(s.takes);
        setNote(`Copied bars ${copyFrom}–${copyFrom + end - start} to bars ${start}–${end} as a new take.`);
      } else if (preset.job === "vocal") {
        const s = await api.makeVocals(p.songId, base.id, {
          preset: preset.id,
          start_bar: start,
          end_bar: end,
          count,
        });
        p.onSong(s.takes);
        setCompareId(null);
      } else if (preset.job === "instrument") {
        const s = await api.addInstrument(p.songId, base.id, { instrument, start_bar: start, end_bar: end, count });
        p.onSong(s.takes);
        setCompareId(null);
      } else if (preset.job === "clear") {
        const s = await api.clearVocals(p.songId, base.id, { layer: lanes[0], start_bar: start, end_bar: end });
        p.onSong(s.takes);
        setNote(`Cleared bars ${start}–${end} as a new take.`);
      } else if (preset.job === "event") {
        const e: ArrEvent = { ...makeEvent("only_808", start, null), length_bars: end - start + 1 };
        p.onArrangement({ ...arrangement, events: [...arrangement.events, e] });
        setNote("Added an 808-only event. Edit or remove it in the Arrange step.");
      } else {
        const s = await api.edit(p.songId, base.id, {
          preset: preset.id,
          prompt,
          start_bar: region.start,
          end_bar: region.end,
          lanes,
          count,
        });
        p.onSong(s.takes);
        setCompareId(null);
      }
    } catch (e) {
      p.onError(e);
    }
  };

  if (songTakes.length === 0 || !base) {
    return (
      <p className="muted">
        The Studio edits a finished song take. Make one in the Arrange step first.
      </p>
    );
  }

  const applyLabel =
    preset.job === "copy"
      ? "Copy now"
      : preset.job === "event"
        ? "Add 808-only event"
        : preset.job === "clear"
          ? "Clear now"
          : `Make ${count} version${count > 1 ? "s" : ""}`;
  const vocalLanes = meta.vocals.layers.filter((l) => base.lanes?.[l.id] || lanes.includes(l.id as AnyLane));
  const extraLanes = Object.keys(base.lanes ?? {}).filter((k) => k === "sample" || k.startsWith("inst_"));
  const leadAssets = p.assets.filter((a) => a.kind === "vocal");
  const placeLead = async () => {
    if (!leadFile) return;
    setNote(null);
    try {
      const s = await api.ownLead(p.songId, base.id, { asset: leadFile, start_bar: leadBar, gain_db: leadDb });
      p.onSong(s.takes);
      setNote("Placed your lead as a new take. Add ad-libs and vocalisms around it with the presets above.");
    } catch (e) {
      p.onError(e);
    }
  };
  const doSwitch = async () => {
    setNote(null);
    try {
      const body: SwitchBody = { bar: sw.bar, takes: Math.min(count, 2), notes: sw.notes };
      if (sw.subgenre) body.subgenre = sw.subgenre;
      if (sw.bpm) body.bpm = Number(sw.bpm);
      if (sw.key_root) body.key_root = sw.key_root;
      if (sw.key_colour) body.key_colour = sw.key_colour;
      const s = await api.beatSwitch(p.songId, base.id, body);
      p.onSong(s.takes);
      setCompareId(null);
      setNote(`Making the new beat from bar ${sw.bar}. Bars before it stay exactly as they are.`);
    } catch (e) {
      p.onError(e);
    }
  };
  const doMove = async () => {
    if (typeof region === "string") return;
    setNote(null);
    try {
      const s = await api.moveVocals(p.songId, base.id, { from_lane: moveFrom, to_lane: moveTo, start_bar: region.start, end_bar: region.end });
      p.onSong(s.takes);
      setNote(`Moved ${laneName(moveFrom, meta)} to ${laneName(moveTo, meta)} in ${regionText} as a new take.`);
    } catch (e) {
      p.onError(e);
    }
  };
  const hasVocalLanes = (["lead", "adlibs", "vocalisms"] as VocalLane[]).some((l) => base.lanes?.[l]);
  const muted = vocalsMuted(base);
  const doSplit = async () => {
    setNote(null);
    try {
      const s = await api.splitVocals(p.songId, base.id);
      p.onSong(s.takes);
      setCompareId(null);
      setNote("Making a version with the vocals muted. It plays and exports as the instrumental.");
    } catch (e) {
      p.onError(e);
    }
  };
  const doUnmute = async () => {
    setNote(null);
    try {
      const s = await api.unmuteVocals(p.songId, base.id);
      p.onSong(s.takes);
      setCompareId(null);
      setNote("Made a version with the vocals playing again.");
    } catch (e) {
      p.onError(e);
    }
  };
  const map = base.tempo_map;
  // the epsilon keeps a seek to a bar line from reading as the end of the bar before
  const curBar = Math.min(total + 0.999, barAtS(map, p.bpm, pos) + 1e-6);
  const sectionStarts = (() => {
    let b = 1;
    return arrangement.sections.map((s) => {
      const first = b;
      b += s.bars;
      return { first, kind: s.kind };
    });
  })();
  const here = [...sectionStarts].reverse().find((s) => s.first <= curBar);
  const hereLabel = here ? meta.arrangement.section_kinds.find((k) => k.id === here.kind)?.label ?? here.kind : "";
  const selFromS = barStartS(map, p.bpm, shown.start);
  const selToS = barStartS(map, p.bpm, shown.end + 1);
  loopRef.current = loopSel ? { from: selFromS, to: selToS } : null;

  const seekS = (s: number) => {
    const el = audioRef.current;
    const t = Math.max(0, Math.min(dur || s, s));
    if (el) el.currentTime = t;
    setPos(t);
  };
  const seekBar = (bar: number) => seekS(barStartS(map, p.bpm, Math.max(1, Math.min(total, bar))));
  const playPause = () => {
    const el = audioRef.current;
    if (!el) return;
    if (!el.paused) {
      el.pause();
      return;
    }
    if (loopSel && (el.currentTime < selFromS || el.currentTime >= selToS)) seekS(selFromS);
    else if (dur && el.currentTime >= dur - 0.05) seekS(0);
    void el.play().catch(p.onError);
  };
  // a press just after a bar or section line goes to the one before, like a CD player
  const backBar = () => seekBar(Math.max(1, Math.ceil(curBar - 1.1)));
  const fwdBar = () => {
    if (Math.floor(curBar) < total) seekBar(Math.floor(curBar) + 1);
  };
  const prevSection = () => seekBar([...sectionStarts].reverse().find((s) => s.first < curBar - 0.1)?.first ?? 1);
  const nextSection = () => {
    const next = sectionStarts.find((s) => s.first > curBar + 0.001);
    if (next) seekBar(next.first);
  };
  keysRef.current = (e: KeyboardEvent) => {
    const t = e.target as HTMLElement | null;
    if (e.ctrlKey || e.metaKey || e.altKey || (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)))) return;
    if (e.key === " ") {
      if (t?.tagName === "BUTTON" || t?.tagName === "A") return; // Space presses the focused button
      e.preventDefault();
      playPause();
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      if (e.shiftKey) prevSection();
      else backBar();
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      if (e.shiftKey) nextSection();
      else fwdBar();
    }
  };
  const showHead = playing || pos > 0;

  const switches = base.tempo_map && base.tempo_map.length > 1 ? base.tempo_map.slice(1).map(([bar]) => bar) : [];
  const parent = base.parent ? byId.get(base.parent) : undefined;
  const inSel = (bar: number) => bar >= shown.start && bar <= shown.end;

  return (
    <div className="studio with-transport">
      <section className="panel">
        <div className="row-head">
          <Head title="Version to edit" info={HELP.versionToEdit} />
          <select aria-label="Version to edit" value={base.id} onChange={(e) => setBaseId(e.target.value)}>
            {songTakes.map((t) => (
              <option key={t.id} value={t.id}>
                {label(t)}
              </option>
            ))}
          </select>
        </div>
        <p className="muted small history" aria-label="History">
          {history.map((t, i) => (
            <span key={t.id}>
              {i > 0 && " → "}
              <button type="button" className={`link ${t.id === base.id ? "now" : ""}`} onClick={() => setBaseId(t.id)}>
                {t.edit ? `${t.edit.label} ${t.edit.start_bar}–${t.edit.end_bar}` : `Take ${t.number}`}
              </button>
            </span>
          ))}
          {parent && (
            <button type="button" className="link" onClick={() => setBaseId(parent.id)}>
              {"  "}Undo
            </button>
          )}
        </p>
      </section>

      <section className="panel">
        <div className="row-head">
          <Head title="Select bars" info={HELP.selectBars} />
          <Seg
            value={snap}
            options={[
              { id: "section", label: "Whole sections" },
              { id: "bar", label: "Bars" },
            ]}
            onChange={(v) => {
              setSnap(v);
              setAnchor(null);
            }}
          />
        </div>
        <div className="gridwrap" ref={gridRef}>
          <div className="grid" style={{ width: total * BAR_W + 86 }}>
            <div className="g-row g-ruler">
              <span className="g-label">Play from</span>
              <div className="g-cells" style={{ width: total * BAR_W }}>
                {Array.from({ length: total }, (_, i) => (
                  <button
                    type="button"
                    key={i}
                    className={`g-tick ${(i + 1) % 4 === 1 ? "phrase" : ""}`}
                    style={{ width: BAR_W }}
                    aria-label={`Play from bar ${i + 1}`}
                    title={`Play from bar ${i + 1}`}
                    onClick={() => {
                      seekBar(i + 1);
                      if (audioRef.current?.paused) playPause();
                    }}
                  >
                    {(i + 1) % 4 === 1 ? i + 1 : ""}
                  </button>
                ))}
                {showHead && <span className="playhead" style={{ left: (curBar - 1) * BAR_W }} />}
              </div>
            </div>
            <div className="g-row g-sections">
              <span className="g-label" />
              {(() => {
                let b = 1;
                return arrangement.sections.map((s) => {
                  const first = b;
                  b += s.bars;
                  return (
                    <button
                      type="button"
                      key={s.id}
                      className={`g-sec k-${s.kind}`}
                      style={{ width: s.bars * BAR_W }}
                      onClick={() => pick(first)}
                      aria-label={`Select ${s.kind}, bars ${first} to ${first + s.bars - 1}`}
                    >
                      {meta.arrangement.section_kinds.find((k) => k.id === s.kind)?.label} · {first}
                    </button>
                  );
                });
              })()}
            </div>
            {[
              ...meta.arrangement.lanes,
              ...extraLanes.map((k) => ({ id: k as AnyLane, label: laneName(k, meta) })),
              ...vocalLanes.map((l) => ({ id: l.id as AnyLane, label: l.label })),
            ].map((lane) => (
              <div className="g-row g-lane" key={lane.id}>
                <span className="g-label">{lane.label}</span>
                <div className="g-cells" style={{ width: total * BAR_W }}>
                  {Array.from({ length: total }, (_, i) => (
                    <button
                      type="button"
                      key={i}
                      className={`g-cell ${(i + 1) % 4 === 1 ? "phrase" : ""} ${inSel(i + 1) ? "sel" : ""} ${inSel(i + 1) && lanes.includes(lane.id) ? "target" : ""}`}
                      style={{ width: BAR_W }}
                      aria-label={`Studio ${lane.label}, bar ${i + 1}`}
                      onClick={() => pick(i + 1)}
                    />
                  ))}
                  {showHead && <span className="playhead" style={{ left: (curBar - 1) * BAR_W }} />}
                </div>
              </div>
            ))}
          </div>
        </div>
        <div className="row">
          <Field label="From bar" info={HELP.fromBar}>
            <input type="number" aria-label="From bar" min={1} max={total} value={start} onChange={(e) => { setStart(Math.max(1, Math.min(total, Number(e.target.value) || 1))); setAnchor(null); }} />
          </Field>
          <Field label="To bar" info={HELP.toBar}>
            <input type="number" aria-label="To bar" min={start} max={total} value={end} onChange={(e) => { setEnd(Math.max(start, Math.min(total, Number(e.target.value) || start))); setAnchor(null); }} />
          </Field>
        </div>
        {anchor !== null && <p className="muted small">Tap the last bar of the selection.</p>}
      </section>

      <section className="panel">
        <Head
          title="What to change"
          info={[HELP.change, ...studio.presets.map((x) => `${x.label}. ${x.help}`)].join("\n")}
        />
        <div className="chips" role="group" aria-label="Presets">
          {studio.presets.map((x) => (
            <button
              key={x.id}
              type="button"
              aria-pressed={presetId === x.id}
              className={presetId === x.id ? "on" : ""}
              disabled={!x.available}
              title={x.available ? x.help : `${x.help} ${x.label} ${x.why}.`}
              onClick={() => setPresetId(x.id)}
            >
              {x.label}
            </button>
          ))}
        </div>
        <p className="muted small">{preset.help}</p>
        <p className={`small ${typeof region === "string" ? "bad" : ""}`} aria-live="polite">
          {typeof region === "string" ? region : `Will change ${regionText}${preset.job === "repaint" ? ` · the engine also hears ${studio.context_bars} bar of context on each side` : ""}.`}
        </p>
        {preset.job === "clear" && (
          <Field label="Clear" info={HELP.clearLayer} hint="which layer">
            <Seg value={lanes[0]} options={meta.vocals.layers} onChange={(id) => setLanes([id as AnyLane])} />
          </Field>
        )}
        {preset.job !== "event" && preset.job !== "vocal" && preset.job !== "clear" && preset.job !== "instrument" && (
          <Field label="Change" info={HELP.lanes} hint="what to change in the selection">
            <div className="chips">
              {meta.arrangement.lanes.map((l) => (
                <button key={l.id} type="button" aria-pressed={lanes.includes(l.id)} className={lanes.includes(l.id) ? "on" : ""} onClick={() => toggleLane(l.id)}>
                  {l.label}
                </button>
              ))}
            </div>
          </Field>
        )}
        {preset.job === "repaint" && (
          <>
            <Field label={preset.id === "free_text" ? "Describe the change" : "Add to the request"} hint={preset.id === "free_text" ? "required" : "optional"} info={HELP.describe}>
              <textarea
                rows={2}
                aria-label="Describe the change"
                value={prompt}
                placeholder={preset.id === "free_text" ? "e.g. darker 808, more space in the drums" : "e.g. more swing, less busy"}
                onChange={(e) => setPrompt(e.target.value)}
              />
            </Field>
            <Field label="Versions to make" info={HELP.versions}>
              <Seg value={count} options={[1, 2, 3, 4].map((n) => ({ id: n, label: String(n) }))} onChange={setCount} />
            </Field>
          </>
        )}
        {preset.job === "vocal" && (
          <>
            <p className="muted small">
              Every section the selection touches is made again for this layer, over the beat{preset.layer !== "lead" ? " and the lead" : ""}, in the song's one voice.
            </p>
            <Field label="Versions to make" info={HELP.versions}>
              <Seg value={count} options={[1, 2, 3, 4].map((n) => ({ id: n, label: String(n) }))} onChange={setCount} />
            </Field>
          </>
        )}
        {preset.job === "instrument" && (
          <>
            <Field label="Instrument" info={HELP.instrument} hint="it goes on a lane of its own">
              <select aria-label="Instrument to add" value={instrument} onChange={(e) => setInstrument(e.target.value)}>
                {meta.instrument_groups.map((g) => (
                  <optgroup key={g} label={g}>
                    {meta.instruments
                      .filter((i) => i.group === g)
                      .map((i) => (
                        <option key={i.id} value={i.id}>
                          {i.label}
                        </option>
                      ))}
                  </optgroup>
                ))}
              </select>
            </Field>
            <p className="muted small">It plays over the beat{base.lanes?.sample ? " and the sample" : ""} in the selected bars only.</p>
            <Field label="Versions to make" info={HELP.versions}>
              <Seg value={count} options={[1, 2, 3, 4].map((n) => ({ id: n, label: String(n) }))} onChange={setCount} />
            </Field>
          </>
        )}
        {preset.job === "copy" && (
          <Field label="Copy from bar" info={HELP.copyFrom} hint={`${end - start + 1} bars, from where?`}>
            <input type="number" aria-label="Copy from bar" min={1} max={total} value={copyFrom} onChange={(e) => setCopyFrom(Math.max(1, Number(e.target.value) || 1))} />
          </Field>
        )}
        <button type="button" className="primary big" disabled={typeof region === "string" || p.busy} onClick={() => void apply()}>
          {p.busy && (preset.job === "repaint" || preset.job === "vocal" || preset.job === "instrument") ? "Making versions…" : applyLabel}
        </button>
        {note && <p className="check ok">{note}</p>}
      </section>

      <section className="panel" aria-label="Vocals and instrumental">
        <Head title="Vocals and instrumental" info={HELP.splitVocals} />
        {muted ? (
          <>
            <p className="check ok">
              The vocals are muted in this version: its mix, stems and exports are the instrumental.
            </p>
            <div className="actions">
              <a className="btn" href={api.exportUrl(p.songId, base.id, "wav")} download>
                Export instrumental (WAV)
              </a>
              <button type="button" disabled={p.busy} onClick={() => void doUnmute()}>
                Unmute vocals
              </button>
            </div>
          </>
        ) : (
          <>
            <p className="muted small">
              {hasVocalLanes
                ? "Mutes the Lead, Ad-libs and Vocalisms lanes. It makes a new version, so this one stays as it is."
                : "Looks for singing inside the Music or Sample lane, moves it to Lead and Ad-libs lanes and mutes them. It makes a new version and needs the engine."}
            </p>
            <button type="button" disabled={p.busy} onClick={() => void doSplit()}>
              Split vocals and mute
            </button>
          </>
        )}
      </section>

      <section className="panel">
        <Head title="Your own lead" info={HELP.ownLead} />
        <p className="muted small">
          Upload a lead you recorded and place it on the bar grid. Then add ad-libs and vocalisms around it with the presets above.
        </p>
        <div className="row">
          <select aria-label="Lead file" value={leadFile} onChange={(e) => setLeadFile(e.target.value)}>
            <option value="">Choose a file…</option>
            {leadAssets.map((a) => (
              <option key={a.name} value={a.name}>
                {a.name} ({a.duration_s.toFixed(1)} s)
              </option>
            ))}
          </select>
          <button type="button" onClick={() => fileRef.current?.click()}>
            Upload…
          </button>
          <input
            ref={fileRef}
            type="file"
            accept="audio/*,.wav,.flac,.mp3,.ogg"
            hidden
            aria-label="Upload a lead"
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f) void p.onUpload(f);
            }}
          />
        </div>
        <div className="row">
          <Field label="Starts on bar" info={HELP.leadBar}>
            <input type="number" aria-label="Lead starts on bar" min={1} max={total} value={leadBar} onChange={(e) => setLeadBar(Math.max(1, Math.min(total, Number(e.target.value) || 1)))} />
          </Field>
          <Field label="Level" info={HELP.leadLevel} hint={`${leadDb} dB`}>
            <input type="range" aria-label="Lead level" min={-24} max={12} value={leadDb} onChange={(e) => setLeadDb(Number(e.target.value))} />
          </Field>
        </div>
        <button type="button" disabled={!leadFile || p.busy} onClick={() => void placeLead()}>
          Place the lead
        </button>
      </section>

      <section className="panel">
        <Head title="Beat switch" info={HELP.beatSwitch} />
        <p className="muted small">
          A new beat from one bar on: another subgenre, key or tempo. It is a second generation joined on the bar line, so
          the bars before it stay exactly as they are. Vocals, sample and instruments after the switch are made again.
          {switches.length > 0 && ` This version already switches at bar ${switches.join(", ")}.`}
        </p>
        <div className="row">
          <Field label="From bar" info={HELP.switchBar}>
            <input type="number" aria-label="Switch from bar" min={2} max={total} value={sw.bar} onChange={(e) => setSw({ ...sw, bar: Math.max(2, Math.min(total, Number(e.target.value) || 2)) })} />
          </Field>
          <Field label="Subgenre" info={HELP.switchSubgenre}>
            <select aria-label="Switch subgenre" value={sw.subgenre} onChange={(e) => {
              const id = e.target.value;
              const preset = id ? meta.presets[id] : null;
              setSw({ ...sw, subgenre: id, bpm: preset ? String(preset.bpm) : "", key_root: "", key_colour: "" });
            }}>
              <option value="">Same</option>
              {meta.subgenres.map((g) => (
                <option key={g.id} value={g.id}>{g.label}</option>
              ))}
            </select>
          </Field>
          <Field label="BPM" info={HELP.switchBpm} hint="blank: unchanged">
            <input type="number" aria-label="Switch BPM" min={60} max={200} value={sw.bpm} onChange={(e) => setSw({ ...sw, bpm: e.target.value })} />
          </Field>
        </div>
        <div className="row">
          <Field label="Key" info={HELP.switchKey}>
            <select aria-label="Switch key" value={sw.key_root} onChange={(e) => setSw({ ...sw, key_root: e.target.value })}>
              <option value="">Same</option>
              {meta.key_roots.map((r) => (
                <option key={r} value={r}>{r}</option>
              ))}
            </select>
          </Field>
          <Field label="Mood" info={HELP.switchMood}>
            <select aria-label="Switch mood" value={sw.key_colour} onChange={(e) => setSw({ ...sw, key_colour: e.target.value })}>
              <option value="">Same</option>
              {meta.options.key_colour.map((k) => (
                <option key={k.id} value={k.id}>{k.label}</option>
              ))}
            </select>
          </Field>
        </div>
        <Field label="Extra words for the new beat" info={HELP.switchNotes} hint="optional">
          <input type="text" aria-label="Switch notes" maxLength={300} value={sw.notes} onChange={(e) => setSw({ ...sw, notes: e.target.value })} />
        </Field>
        <button type="button" disabled={p.busy || (!sw.subgenre && !sw.bpm && !sw.key_root && !sw.key_colour)} onClick={() => void doSwitch()}>
          Switch the beat at bar {sw.bar}
        </button>
      </section>

      {hasVocalLanes && (
        <section className="panel">
          <Head title="Move vocals between lanes" info={HELP.moveVocals} />
          <p className="muted small">
            Moves what is in the selected bars ({regionText}) from one vocal lane to another, no AI. Use it to put backing from a draft on Vocalisms.
          </p>
          <div className="row">
            <Field label="From" info={HELP.moveFrom}>
              <select aria-label="Move from lane" value={moveFrom} onChange={(e) => setMoveFrom(e.target.value as VocalLane)}>
                {(["lead", "adlibs", "vocalisms"] as VocalLane[]).filter((l) => base.lanes?.[l]).map((l) => (
                  <option key={l} value={l}>{laneName(l, meta)}</option>
                ))}
              </select>
            </Field>
            <Field label="To" info={HELP.moveTo}>
              <select aria-label="Move to lane" value={moveTo} onChange={(e) => setMoveTo(e.target.value as VocalLane)}>
                {(["lead", "adlibs", "vocalisms"] as VocalLane[]).map((l) => (
                  <option key={l} value={l}>{laneName(l, meta)}</option>
                ))}
              </select>
            </Field>
          </div>
          <button type="button" disabled={p.busy || moveFrom === moveTo || typeof region === "string"} onClick={() => void doMove()}>
            Move {regionText}
          </button>
        </section>
      )}

      <section className="panel">
        <Head title={`Versions of ${label(base)}`} about="these versions" info={HELP.versionsOf} />
        {candidates.length === 0 && <p className="muted">Nothing yet. Pick a preset and press the button.</p>}
        {compare && (
          <AbPlayer
            songId={p.songId}
            version={p.version}
            a={base}
            b={compare}
            fromS={fromS}
            toS={toS}
            stop={abStop}
            onPlay={() => audioRef.current?.pause()}
          />
        )}
        {candidates.map((t) => (
          <article key={t.id} className={`take ${t.rating ?? ""} ${t.status}`}>
            <header>
              <strong>Take {t.number}</strong>
              <span className="muted small">
                {t.edit?.label}, {t.edit && t.edit.start_bar === t.edit.end_bar ? `bar ${t.edit.start_bar}` : `bars ${t.edit?.start_bar}–${t.edit?.end_bar}`}
              </span>
              {t.status === "queued" && <span className="badge">Waiting</span>}
              {t.status === "running" && (
                <span className="badge running">
                  {t.edit?.kind === "vocal" ? `Singing… ${t.edit.steps_done ?? 0}/${t.edit.steps_total ?? "?"}` : t.edit?.kind === "beat_switch" ? "Making the new beat…" : "Repainting…"}
                </span>
              )}
              {t.status === "processing" && <span className="badge running">Splicing…</span>}
              {t.status === "failed" && <span className="badge bad">Failed</span>}
              {t.rating === "keep" && <span className="badge keep">Kept</span>}
            </header>
            {t.status === "failed" && <p className="error">{t.error}</p>}
            {(t.status === "queued" || t.status === "running" || t.status === "processing") && <div className="bar" aria-hidden />}
            {t.status === "ok" && (
              <>
                {t.edit?.prompt && <p className="muted small">{t.edit.prompt}</p>}
                {t.edit && t.edit.kind === "repaint" && (t.edit.timing_match ?? 0) > 0 && (
                  <p className="muted small">
                    Matched level {t.edit.gain_db ?? 0} dB
                    {t.edit.shift_ms ? `, timing moved ${t.edit.shift_ms} ms` : ", timing already on the grid"}.
                  </p>
                )}
                {t.edit?.failed && t.edit.failed.length > 0 && (
                  <p className="check drift">
                    ⚠ {t.edit.failed.length} part{t.edit.failed.length > 1 ? "s" : ""} could not be made: {t.edit.failed.map((f) => f.step).join("; ")}
                  </p>
                )}
                {t.edit?.length_note && <p className="check drift">⚠ {t.edit.length_note}</p>}
                {t.edit && t.edit.removed.length > 0 && <p className="check drift">Removed from your description: {t.edit.removed.join(", ")}</p>}
                <div className="actions">
                  <button type="button" className={compare?.id === t.id ? "on" : ""} onClick={() => setCompareId(t.id)}>
                    Compare
                  </button>
                  <button type="button" className={t.rating === "keep" ? "on" : ""} onClick={() => p.onRate(t.id, t.rating === "keep" ? null : "keep")}>
                    {t.rating === "keep" ? "Kept ✓" : "Keep"}
                  </button>
                  <button type="button" onClick={() => p.onRate(t.id, "discard")}>
                    Discard
                  </button>
                  <button type="button" onClick={() => setBaseId(t.id)}>
                    Edit this one
                  </button>
                </div>
              </>
            )}
            {t.status !== "queued" && t.status !== "running" && t.status !== "processing" && (
              <button type="button" className="link danger" onClick={() => p.onDelete(t.id)}>
                Delete take
              </button>
            )}
          </article>
        ))}
      </section>

      <div className="transport" role="group" aria-label="Song player">
        <audio
          ref={audioRef}
          preload="auto"
          src={api.audioUrl(p.songId, base.id, p.version)}
          onLoadedMetadata={(e) => {
            const el = e.currentTarget;
            setDur(el.duration || 0);
            if (posRef.current > 0 && posRef.current < el.duration) el.currentTime = posRef.current;
            else setPos(0);
          }}
          onPlay={() => {
            setPlaying(true);
            setAbStop((n) => n + 1);
          }}
          onPause={() => setPlaying(false)}
          onEnded={() => setPlaying(false)}
          onSeeked={(e) => setPos(e.currentTarget.currentTime)}
        />
        <div className="t-buttons">
          <button type="button" aria-label="Previous section" title="Previous section (Shift+←)" onClick={prevSection}>
            <Icon name="prev" />
          </button>
          <button type="button" aria-label="Back one bar" title="Back one bar (←)" onClick={backBar}>
            <Icon name="back" />
          </button>
          <button
            type="button"
            className="primary t-play"
            aria-label={playing ? "Pause song" : "Play song"}
            title={`${playing ? "Pause" : "Play"} (Space)`}
            onClick={playPause}
          >
            <Icon name={playing ? "pause" : "play"} />
          </button>
          <button type="button" aria-label="Forward one bar" title="Forward one bar (→)" onClick={fwdBar}>
            <Icon name="fwd" />
          </button>
          <button type="button" aria-label="Next section" title="Next section (Shift+→)" onClick={nextSection}>
            <Icon name="next" />
          </button>
        </div>
        <div className="t-where" aria-live="off">
          <strong>Bar {Math.floor(curBar)}</strong>
          <span className="muted small">{hereLabel}</span>
        </div>
        <input
          type="range"
          className="t-seek"
          aria-label="Position in the song"
          min={0}
          max={dur || 0}
          step={0.01}
          value={Math.min(pos, dur || 0)}
          onChange={(e) => seekS(Number(e.target.value))}
        />
        <span className="muted small t-time">
          {clock(pos)} / {clock(dur)}
        </span>
        <label className="muted small t-loop">
          <input type="checkbox" checked={loopSel} onChange={(e) => setLoopSel(e.target.checked)} /> Loop {regionText}
        </label>
        <span className="muted small t-ver" title="The player plays the version you are editing">
          {label(base)}
        </span>
      </div>
    </div>
  );
}
