import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import { makeEvent } from "./Arrangement";
import { Field, Head, Seg } from "./controls";
import { HELP } from "./help";
import { barAtS, barStartS } from "./tempo";
import type { AnyLane, ArrEvent, Arrangement as Arr, Asset, Meta, Section, SwitchBody, Take, TakeSection, VocalLane } from "./types";
import SectionsPanel from "./SectionsPanel";
import StudioVocals from "./StudioVocals";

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

/** A take's sections as {id, kind, bars, name}. Same rules as sectionmap.take_sections: a take made
 *  before sections were recorded gets the plan's ids by position. Each keeps the vocal plan of the
 *  Arrange section it came from. */
export function takeSections(take: Take | null, plan: Arr): Section[] {
  const byId = new Map(plan.sections.map((s) => [s.id, s]));
  const blank = plan.sections[0]?.vocals;
  const src: TakeSection[] =
    take?.sections ??
    (take?.structure && take.structure.length !== plan.sections.length
      ? take.structure.map((s, i) => ({ id: `sec${i + 1}`, kind: s.kind, bars: s.bars, name: "" }))
      : (take?.structure ?? plan.sections).map((s, i) => ({
          id: plan.sections[i]?.id ?? `sec${i + 1}`,
          kind: s.kind,
          bars: s.bars,
          name: plan.sections[i]?.name ?? "",
        })));
  return src.map((x) => ({ ...x, vocals: (byId.get(x.id)?.vocals ?? blank) as Section["vocals"] }));
}

const sectionLabel = (s: { kind: string; name?: string }, meta: Meta) =>
  s.name || meta.arrangement.section_kinds.find((k) => k.id === s.kind)?.label || s.kind;

const spanText = (t: Take) =>
  t.edit ? (t.edit.start_bar === t.edit.end_bar ? `bar ${t.edit.start_bar}` : `bars ${t.edit.start_bar}–${t.edit.end_bar}`) : "";

/** What the last edit did that is worth knowing: level and timing match, parts that failed, removed words. */
function EditNotes({ t }: { t: Take }) {
  const e = t.edit;
  if (!e) return null;
  return (
    <>
      {e.prompt && <p className="muted small">“{e.prompt}”</p>}
      {e.kind === "repaint" && (e.timing_match ?? 0) > 0 && (
        <p className="muted small">
          Matched level {e.gain_db ?? 0} dB{e.shift_ms ? `, timing moved ${e.shift_ms} ms` : ", timing already on the grid"}.
        </p>
      )}
      {e.failed && e.failed.length > 0 && (
        <p className="check drift">
          ⚠ {e.failed.length} part{e.failed.length > 1 ? "s" : ""} could not be made: {e.failed.map((f) => f.step).join("; ")}
        </p>
      )}
      {e.length_note && <p className="check drift">⚠ {e.length_note}</p>}
      {e.removed.length > 0 && <p className="check drift">Removed from your description: {e.removed.join(", ")}</p>}
    </>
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
  const { meta } = p;
  const plan = p.arrangement; // the Arrange step's plan; the Studio uses the song's own sections
  const studio = meta.studio;
  const planTotal = plan.sections.reduce((n, s) => n + s.bars, 0);
  const songTakes = useMemo(() => p.takes.filter((t) => t.kind === "song" && t.status === "ok" && t.lanes), [p.takes]);

  const [rootId, setRootId] = useState<string | null>(null);
  // "+" on a section: add one after it, a repeat of a section or new music modelled on one
  const [adding, setAdding] = useState<{ after: number; from: number; fresh: boolean } | null>(null);
  const [start, setStart] = useState(1);
  const [end, setEnd] = useState(Math.min(8, Math.max(planTotal, 1)));
  const [anchor, setAnchor] = useState<number | null>(null);
  const [snap, setSnap] = useState<"section" | "bar">("section");
  const [presetId, setPresetId] = useState("harder_drums");
  const [lanes, setLanes] = useState<AnyLane[]>(["drums"]);
  const [prompt, setPrompt] = useState("");
  const count = 1; // an edit replaces the bars in the song, so there is one result
  const [copyFrom, setCopyFrom] = useState(1);
  const [note, setNote] = useState<string | null>(null);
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
  const resumeRef = useRef(false);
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

  // Edits apply in place. On disk every edit is still a take made from the one before (that chain
  // is what Undo walks back), but the screen only ever shows the newest finished one: the song.
  // rootId is where to start following edits from; it moves to the parent on Undo so that the
  // screen stays on the same song when that song has branches (several vocal versions, say)
  const roots = songTakes.filter((t) => !t.parent);
  const live = (k: Take) => k.rating !== "discard";
  const tips = songTakes.filter((t) => live(t) && !songTakes.some((k) => k.parent === t.id && live(k)));
  const start0 = songTakes.find((t) => t.id === rootId) ?? roots[roots.length - 1] ?? null;
  const base = useMemo(() => {
    let cur = start0;
    for (let i = 0; cur && i < 200; i++) {
      const id: string = cur.id;
      const kids = songTakes.filter((k) => k.parent === id && k.rating !== "discard");
      if (kids.length === 0) break;
      cur = kids[kids.length - 1];
    }
    return cur;
  }, [start0, songTakes]);
  // the song's sections as they are in its audio (fixed or rearranged here), with the plan's events
  const arrangement: Arr = useMemo(() => ({ ...plan, sections: takeSections(base, plan) }), [base, plan]);
  const total = arrangement.sections.reduce((n, s) => n + s.bars, 0);
  const preset = studio.presets.find((x) => x.id === presetId) ?? studio.presets[0];

  // the vocals switch changes the mix of the same take, so it is part of the audio's address
  const audioVersion = `${p.version}${base && vocalsMuted(base) ? "-novox" : ""}`;
  // a finished edit is a new file: carry on from the same place, playing if it was
  useEffect(() => {
    resumeRef.current = playing;
    setPlaying(false);
  }, [base?.id, audioVersion]); // eslint-disable-line react-hooks/exhaustive-deps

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
  // an edit being made, or one that failed, on top of the song
  const pending = useMemo(() => p.takes.filter((t) => base && t.parent === base.id && t.status !== "ok"), [p.takes, base]);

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
        setNote(`Copied bars ${copyFrom}–${copyFrom + end - start} to bars ${start}–${end}.`);
      } else if (preset.job === "vocal") {
        const s = await api.makeVocals(p.songId, base.id, {
          preset: preset.id,
          start_bar: start,
          end_bar: end,
          count,
        });
        p.onSong(s.takes);
      } else if (preset.job === "instrument") {
        const s = await api.addInstrument(p.songId, base.id, { instrument, start_bar: start, end_bar: end, count });
        p.onSong(s.takes);
      } else if (preset.job === "clear") {
        const s = await api.clearVocals(p.songId, base.id, { layer: lanes[0], start_bar: start, end_bar: end });
        p.onSong(s.takes);
        setNote(`Cleared bars ${start}–${end}.`);
      } else if (preset.job === "event") {
        const e: ArrEvent = { ...makeEvent("only_808", start, null), length_bars: end - start + 1 };
        p.onArrangement({ ...plan, events: [...plan.events, e] });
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
          : "Apply";
  const vocalLanes = meta.vocals.layers.filter((l) => base.lanes?.[l.id] || lanes.includes(l.id as AnyLane));
  const extraLanes = Object.keys(base.lanes ?? {}).filter((k) => k === "sample" || k.startsWith("inst_"));
  const leadAssets = p.assets.filter((a) => a.kind === "vocal");
  const placeLead = async () => {
    if (!leadFile) return;
    setNote(null);
    try {
      const s = await api.ownLead(p.songId, base.id, { asset: leadFile, start_bar: leadBar, gain_db: leadDb });
      p.onSong(s.takes);
      setNote("Placed your lead. Add ad-libs and vocalisms around it with the presets above.");
    } catch (e) {
      p.onError(e);
    }
  };
  const doSwitch = async () => {
    setNote(null);
    try {
      const body: SwitchBody = { bar: sw.bar, takes: count, notes: sw.notes };
      if (sw.subgenre) body.subgenre = sw.subgenre;
      if (sw.bpm) body.bpm = Number(sw.bpm);
      if (sw.key_root) body.key_root = sw.key_root;
      if (sw.key_colour) body.key_colour = sw.key_colour;
      const s = await api.beatSwitch(p.songId, base.id, body);
      p.onSong(s.takes);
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
      setNote(`Moved ${laneName(moveFrom, meta)} to ${laneName(moveTo, meta)} in ${regionText}.`);
    } catch (e) {
      p.onError(e);
    }
  };
  const hasVocalLanes = (["lead", "adlibs", "vocalisms"] as VocalLane[]).some((l) => base.lanes?.[l]);
  const map = base.tempo_map;
  // the epsilon keeps a seek to a bar line from reading as the end of the bar before
  const curBar = Math.min(total + 0.999, barAtS(map, p.bpm, pos) + 1e-6);
  const sectionStarts = (() => {
    let b = 1;
    return arrangement.sections.map((s) => {
      const first = b;
      b += s.bars;
      return { first, kind: s.kind, name: s.name };
    });
  })();
  const here = [...sectionStarts].reverse().find((s) => s.first <= curBar);
  const hereLabel = here ? sectionLabel(here, meta) : "";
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
  // a song as it is now: the take it started from, how many edits, and the last one
  const songName = (t: Take) => {
    let first = t;
    let edits = 0;
    for (let i = 0; first.parent && i < 200; i++) {
      const up = byId.get(first.parent);
      if (!up) break;
      first = up;
      edits++;
    }
    return (
      `Song take ${first.number}` +
      (edits ? ` · ${edits} edit${edits > 1 ? "s" : ""}, last ${t.edit?.label ?? ""}` : "") +
      (vocalsMuted(t) ? " · vocals off" : "")
    );
  };
  // adding and removing sections rebuilds the song from its own audio, like a rearrange
  const reorder = async (order: number[], fresh: number[], done: string) => {
    setNote(null);
    try {
      const s = await api.rearrange(p.songId, base.id, { order, smooth: true, fresh });
      p.onSong(s.takes);
      setNote(done);
    } catch (e) {
      p.onError(e);
    }
  };
  const removeSection = async (i: number) => {
    const s = arrangement.sections[i];
    const first = arrangement.sections.slice(0, i).reduce((n, x) => n + x.bars, 1);
    const what = `${sectionLabel(s, meta)}, bars ${first}–${first + s.bars - 1}`;
    if (!window.confirm(`Remove the ${what}? The song gets ${s.bars} bars shorter and the join is smoothed.`)) return;
    const order = arrangement.sections.map((_x, k) => k).filter((k) => k !== i);
    await reorder(order, [], `Removing the ${what}.`);
  };
  const addSection = async () => {
    if (!adding) return;
    const order = arrangement.sections.map((_x, k) => k);
    order.splice(adding.after + 1, 0, adding.from);
    const src = arrangement.sections[adding.from];
    setAdding(null);
    await reorder(
      order,
      adding.fresh ? [adding.after + 1] : [],
      adding.fresh
        ? `Making a new ${sectionLabel(src, meta)} of ${src.bars} bars, then fitting it in.`
        : `Adding a repeat of the ${sectionLabel(src, meta)}.`,
    );
  };
  const addedBars = adding ? arrangement.sections[adding.from]?.bars ?? 0 : 0;

  const undo = () => {
    if (!base.edit) return;
    if (!window.confirm(`Undo "${base.edit.label}, ${spanText(base)}"? It cannot be redone.`)) return;
    setRootId(base.parent ?? null);
    p.onDelete(base.id);
    setNote(null);
  };
  const inSel = (bar: number) => bar >= shown.start && bar <= shown.end;

  return (
    <div className="studio with-transport">
      <section className="panel">
        <div className="row-head">
          <Head title="Song" info={HELP.versionToEdit} />
          {tips.length > 1 && (
            <select aria-label="Song take to edit" value={base.id} onChange={(e) => setRootId(e.target.value)}>
              {tips.map((t) => (
                <option key={t.id} value={t.id}>
                  {songName(t)}
                </option>
              ))}
            </select>
          )}
        </div>
        <p className="muted small history" aria-label="History">
          {history.length <= 1
            ? "No edits yet."
            : history.map((t, i) => (
                <span key={t.id} className={t.id === base.id ? "now" : ""}>
                  {i > 0 && " → "}
                  {t.edit ? `${t.edit.label} ${t.edit.start_bar}–${t.edit.end_bar}` : `Take ${t.number}`}
                </span>
              ))}
          {base.edit && (
            <button type="button" className="link" disabled={p.busy} onClick={undo}>
              Undo {base.edit.label}
            </button>
          )}
        </p>
        {base.edit && <EditNotes t={base} />}
        {pending.map((t) => (
          <div key={t.id} className={`pending ${t.status}`} aria-live="polite">
            <p className="small">
              {t.status === "failed" ? (
                <span className="bad">
                  {t.edit?.label} failed: {t.error}
                </span>
              ) : (
                <>
                  <strong>{t.edit?.label}</strong>, {spanText(t)}:{" "}
                  {t.edit?.kind === "rearrange"
                    ? `smoothing the joins… ${t.edit.steps_done ?? 0}/${t.edit.steps_total ?? "?"}`
                    : t.status === "queued"
                    ? "waiting…"
                    : t.status === "processing"
                      ? "splicing it in…"
                      : t.edit?.kind === "vocal"
                        ? `singing… ${t.edit.steps_done ?? 0}/${t.edit.steps_total ?? "?"}`
                        : t.edit?.kind === "beat_switch"
                          ? "making the new beat…"
                          : "repainting…"}
                </>
              )}
              {t.status === "failed" && (
                <button type="button" className="link" onClick={() => p.onDelete(t.id)}>
                  Dismiss
                </button>
              )}
            </p>
            {t.status !== "failed" && <div className="bar" aria-hidden />}
          </div>
        ))}
      </section>

      <SectionsPanel
        meta={meta}
        sections={arrangement.sections}
        busy={p.busy}
        onSave={async (sections) => {
          setNote(null);
          try {
            const s = await api.setSections(p.songId, base.id, sections);
            p.onSong(s.takes);
          } catch (e) {
            p.onError(e);
          }
        }}
        onRearrange={async (order, smooth) => {
          setNote(null);
          try {
            const s = await api.rearrange(p.songId, base.id, { order, smooth });
            p.onSong(s.takes);
            setNote(smooth ? "Rebuilding the song in the new order, then smoothing each join." : "Rebuilt the song in the new order.");
          } catch (e) {
            p.onError(e);
          }
        }}
      />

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
                return arrangement.sections.map((s, i) => {
                  const first = b;
                  b += s.bars;
                  return (
                    <div key={`${s.id}-${i}`} className={`g-sec-wrap k-${s.kind}`} style={{ width: s.bars * BAR_W }}>
                      <button
                        type="button"
                        className={`g-sec k-${s.kind}`}
                        onClick={() => pick(first)}
                        aria-label={`Select ${s.kind}, bars ${first} to ${first + s.bars - 1}`}
                      >
                        {sectionLabel(s, meta)} · {first}
                      </button>
                      <button
                        type="button"
                        className="g-sec-tool"
                        aria-label={`Add a section after ${sectionLabel(s, meta)} at bar ${first}`}
                        title="Add a section after this one"
                        disabled={p.busy}
                        onClick={() => setAdding({ after: i, from: i, fresh: true })}
                      >
                        +
                      </button>
                      <button
                        type="button"
                        className="g-sec-tool"
                        aria-label={`Remove ${sectionLabel(s, meta)} at bar ${first}`}
                        title="Remove this section"
                        disabled={p.busy || arrangement.sections.length < 2}
                        onClick={() => void removeSection(i)}
                      >
                        −
                      </button>
                    </div>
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
        {adding && (
          <div className="add-section" role="group" aria-label="Add a section">
            <p className="small">
              <strong>Add a section after the {sectionLabel(arrangement.sections[adding.after], meta)}</strong>: the song gets {addedBars} bars
              longer ({total} → {total + addedBars}).
            </p>
            <div className="row">
              <Field label="Like" info={HELP.addSection}>
                <select
                  aria-label="Section to model it on"
                  value={adding.from}
                  onChange={(e) => setAdding({ ...adding, from: Number(e.target.value) })}
                >
                  {arrangement.sections.map((s, k) => (
                    <option key={`${s.id}-${k}`} value={k}>
                      {sectionLabel(s, meta)}, bars {arrangement.sections.slice(0, k).reduce((n, x) => n + x.bars, 1)}–
                      {arrangement.sections.slice(0, k + 1).reduce((n, x) => n + x.bars, 0)} ({s.bars} bars)
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Make it" info={HELP.addSection}>
                <Seg
                  value={adding.fresh ? "new" : "repeat"}
                  options={[
                    { id: "new", label: "New music" },
                    { id: "repeat", label: "A repeat" },
                  ]}
                  onChange={(v) => setAdding({ ...adding, fresh: v === "new" })}
                />
              </Field>
            </div>
            <p className="muted small">
              {adding.fresh
                ? "The engine makes new bars in the same sound and groove, flowing from what comes before. It starts without vocals; add them with the vocal presets."
                : "An exact copy of that section's audio, vocals included, with the joins smoothed."}
            </p>
            <div className="actions">
              <button type="button" className="primary" disabled={p.busy || (adding.fresh && addedBars > studio.max_region_bars)} onClick={() => void addSection()}>
                Add the section
              </button>
              <button type="button" onClick={() => setAdding(null)}>
                Cancel
              </button>
            </div>
            {adding.fresh && addedBars > studio.max_region_bars && (
              <p className="small bad">New music is at most {studio.max_region_bars} bars at a time; pick a shorter section or a repeat.</p>
            )}
          </div>
        )}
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
          </>
        )}
        {preset.job === "vocal" && (
          <>
            <p className="muted small">
              Every section the selection touches is made again for this layer, over the beat{preset.layer !== "lead" ? " and the lead" : ""}, in the song's one voice.
            </p>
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
          </>
        )}
        {preset.job === "copy" && (
          <Field label="Copy from bar" info={HELP.copyFrom} hint={`${end - start + 1} bars, from where?`}>
            <input type="number" aria-label="Copy from bar" min={1} max={total} value={copyFrom} onChange={(e) => setCopyFrom(Math.max(1, Number(e.target.value) || 1))} />
          </Field>
        )}
        <button type="button" className="primary big" disabled={typeof region === "string" || p.busy} onClick={() => void apply()}>
          {p.busy && (preset.job === "repaint" || preset.job === "vocal" || preset.job === "instrument") ? "Applying…" : applyLabel}
        </button>
        {note && <p className="check ok">{note}</p>}
      </section>

      <StudioVocals
        songId={p.songId}
        meta={meta}
        base={base}
        sections={arrangement.sections}
        busy={p.busy}
        working={pending.some((t) => t.status !== "failed")}
        onSong={p.onSong}
        onError={p.onError}
      />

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

      <div className="transport" role="group" aria-label="Song player">
        <audio
          ref={audioRef}
          preload="auto"
          src={api.audioUrl(p.songId, base.id, audioVersion)}
          onLoadedMetadata={(e) => {
            const el = e.currentTarget;
            setDur(el.duration || 0);
            if (posRef.current > 0 && posRef.current < el.duration) el.currentTime = posRef.current;
            else setPos(0);
            if (resumeRef.current) void el.play().catch(() => undefined);
            resumeRef.current = false;
          }}
          onPlay={() => setPlaying(true)}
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
        <span className="muted small t-ver" title="The player plays the song as it is now, with every edit">
          {songName(base)}
        </span>
      </div>
    </div>
  );
}
