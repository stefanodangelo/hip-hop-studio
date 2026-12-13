import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import { makeEvent, span, summary } from "./Arrangement";
import { Confirm, Field, Head, Info, Seg } from "./controls";
import { barFrac, ContextMenu, Dialog, Icon, laneColor, laneName, useBarWidth, useHeadWidth, usePeaks, Wave, type MenuItem } from "./daw";
import { HELP } from "./help";
import { barAtS, barStartS } from "./tempo";
import type { AnyLane, ArrEvent, Arrangement as Arr, Asset, Meta, Section, SwitchBody, Take, TakeSection, VocalLane } from "./types";
import BringInVocals from "./BringInVocals";
import SectionStrip from "./SectionStrip";
import StudioVocals, { prefillLyrics, VocalsSwitch } from "./StudioVocals";

const BEAT_H = 64;
const VOX_H = 52;

const clock = (s: number) => {
  const t = Math.max(0, Math.floor(s));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
};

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
      {e.notes?.map((n) => (
        <p key={n} className="muted small">
          {n}
        </p>
      ))}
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
  /** The song was started from an audio file. */
  imported: boolean;
  onUpload: (f: File) => Promise<Asset | undefined>;
  onSong: (takes: Take[]) => void;
  onArrangement: (a: Arr) => void;
  onRate: (takeId: string, r: "keep" | "discard" | null) => void;
  onDelete: (takeId: string) => void;
  onError: (e: unknown) => void;
  /** The song's key, for the transport display. */
  keyName?: string;
  /** Events are set in Arrange: a click on one goes there. */
  onGoArrange?: () => void;
};

/** Which tab of the inspector, and the groups the presets are shown in. */
type Tab = "selection" | "vocals" | "song";
const GROUPS: { name: string; jobs: Preset["job"][] }[] = [
  { name: "Beat", jobs: ["repaint", "event"] },
  { name: "Music", jobs: ["instrument", "copy", "lego"] },
  { name: "Vocals", jobs: ["vocal", "clear"] },
];
const groupOf = (x: Preset) => (x.id === "free_text" ? null : GROUPS.find((g) => g.jobs.includes(x.job))?.name ?? "Beat");

export default function Studio(p: Props) {
  const { meta } = p;
  const plan = p.arrangement; // the Arrange step's plan; the Studio uses the song's own sections
  const studio = meta.studio;
  const planTotal = plan.sections.reduce((n, s) => n + s.bars, 0);
  const songTakes = useMemo(() => p.takes.filter((t) => t.kind === "song" && t.status === "ok" && t.lanes), [p.takes]);

  const [rootId, setRootId] = useState<string | null>(null);
  // "+" on a line between sections: add one there (after -1 is the start), a repeat of a section
  // or new music modelled on one
  const [adding, setAdding] = useState<{ after: number; from: number; fresh: boolean } | null>(null);
  const [removing, setRemoving] = useState<number | null>(null); // "−" on a section asks first
  const [orderSlot, setOrderSlot] = useState<HTMLDivElement | null>(null);
  const [start, setStart] = useState(1);
  const [end, setEnd] = useState(Math.max(1, Math.min(plan.sections[0]?.bars ?? 8, planTotal || 8)));
  const [anchor, setAnchor] = useState<number | null>(null);
  const [snap, setSnap] = useState<"section" | "bar">("section");
  const [presetId, setPresetId] = useState("harder_drums");
  const [lanes, setLanes] = useState<AnyLane[]>(["drums"]);
  const [prompt, setPrompt] = useState("");
  const count = 1; // an edit replaces the bars in the song, so there is one result
  const [copyFrom, setCopyFrom] = useState(1);
  const [note, setNote] = useState<string | null>(null);
  const [instrument, setInstrument] = useState("strings_section");
  const [sw, setSw] = useState<{ bar: number; subgenre: string; bpm: string; key_root: string; key_colour: string; notes: string }>({
    bar: 1, subgenre: "", bpm: "", key_root: "", key_colour: "", notes: "",
  });
  const [moveFrom, setMoveFrom] = useState<VocalLane>("adlibs");
  const [moveTo, setMoveTo] = useState<VocalLane>("vocalisms");
  const [tab, setTab] = useState<Tab>("selection");
  const [menu, setMenu] = useState<{ x: number; y: number; lane: string | null } | null>(null);
  const [histOpen, setHistOpenRaw] = useState(() => localStorage.getItem("hhs.history") === "1");
  const setHistOpen = (v: boolean) => {
    setHistOpenRaw(v);
    localStorage.setItem("hhs.history", v ? "1" : "0");
  };
  const [switchOpen, setSwitchOpen] = useState(false);
  const [moveAsk, setMoveAsk] = useState<{ from: VocalLane; to: VocalLane } | null>(null);
  const [ghost, setGhost] = useState<{ lane: string; to: string | null } | null>(null);
  const [ask, setAsk] = useState(""); // the Describe it bar
  const askRef = useRef<HTMLInputElement>(null);
  const dragRef = useRef<{ mode: "sel" | "maybe-move" | "move"; bar: number; x: number; y: number; lane: string } | null>(null);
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
  const HEAD = useHeadWidth(); // the track headers on the left of the timeline
  const fit = useBarWidth(total, HEAD);
  const barW = fit.barW;
  const peaks = usePeaks(p.songId, base?.id, !!base && base.status === "ok");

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
    const x = (headBar - 1) * barW;
    if (x < wrap.scrollLeft || x > wrap.scrollLeft + wrap.clientWidth - HEAD - 3 * barW) wrap.scrollLeft = Math.max(0, x - 2 * barW);
  }, [headBar, playing, barW]);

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

  const apply = async (over?: { preset: Preset; prompt: string }) => {
    const preset = over?.preset ?? presetNow;
    const prompt = over ? over.prompt : promptNow;
    const region = resolveRegion(preset, start, end, arrangement, total, studio.max_region_bars);
    const lanes = over ? (lanesNow.every((l) => l === "drums" || l === "music") ? lanesNow : (["drums", "music"] as AnyLane[])) : lanesNow;
    if (!base || typeof region === "string") {
      if (typeof region === "string") p.onError(new Error(region));
      return;
    }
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
        if (over) setAsk("");
      }
    } catch (e) {
      p.onError(e);
    }
  };
  const presetNow = preset;
  const promptNow = prompt;
  const lanesNow = lanes;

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
  const extraLanes = Object.keys(base.lanes ?? {}).filter((k) => k === "sample" || k.startsWith("inst_"));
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
  const doMove = async (from: VocalLane = moveFrom, to: VocalLane = moveTo) => {
    if (typeof region === "string") return;
    setNote(null);
    try {
      const s = await api.moveVocals(p.songId, base.id, { from_lane: from, to_lane: to, start_bar: region.start, end_bar: region.end });
      p.onSong(s.takes);
      setNote(`Moved ${laneName(from, meta)} to ${laneName(to, meta)} in ${regionText}.`);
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
      const s = await api.rearrange(p.songId, base.id, { order, smooth: !p.imported, fresh });
      p.onSong(s.takes);
      setNote(done);
    } catch (e) {
      p.onError(e);
    }
  };
  const sectionWhat = (i: number) => {
    const s = arrangement.sections[i];
    const first = arrangement.sections.slice(0, i).reduce((n, x) => n + x.bars, 1);
    return `${sectionLabel(s, meta)}, bars ${first}–${first + s.bars - 1}`;
  };
  const removeSection = async (i: number) => {
    setRemoving(null);
    const what = sectionWhat(i);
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
  const addedWhere = !adding ? "" : adding.after < 0 ? "at the start" : `after the ${sectionLabel(arrangement.sections[adding.after], meta)}`;

  const undo = () => {
    if (!base.edit) return;
    if (!window.confirm(`Undo "${base.edit.label}, ${spanText(base)}"? It cannot be redone.`)) return;
    setRootId(base.parent ?? null);
    p.onDelete(base.id);
    setNote(null);
  };
  const inSel = (bar: number) => bar >= shown.start && bar <= shown.end;
  const vocalIds = meta.vocals.layers.map((l) => l.id as VocalLane);
  const beatRows = [
    ...meta.arrangement.lanes.map((l) => l.id as string),
    ...extraLanes,
  ];
  const changing: string[] = preset.job === "repaint" || preset.job === "copy" || preset.job === "clear" ? lanes : [...preset.lanes];
  const targetable = (lane: string) =>
    preset.job === "clear" ? vocalIds.includes(lane as VocalLane) : (preset.job === "repaint" || preset.job === "copy") && meta.arrangement.lanes.some((l) => l.id === lane);
  const target = (lane: string) => {
    if (!targetable(lane)) return;
    if (preset.job === "clear") setLanes([lane as AnyLane]);
    else toggleLane(lane as AnyLane);
  };
  const setLevel = (lane: string, db: number) => {
    const levels = { ...plan.levels };
    if (db === 0) delete levels[lane as AnyLane];
    else levels[lane as AnyLane] = db;
    p.onArrangement({ ...plan, levels });
  };
  const firsts = arrangement.sections.reduce<number[]>((a, _s, i) => [...a, i === 0 ? 1 : a[i - 1] + arrangement.sections[i - 1].bars], []);
  const secIndexAt = (bar: number) => {
    const i = firsts.findIndex((f, k) => bar >= f && bar < f + arrangement.sections[k].bars);
    return i < 0 ? arrangement.sections.length - 1 : i;
  };
  const selSec = arrangement.sections[secIndexAt(shown.start)];
  const lyricsNow = prefillLyrics(base, arrangement.sections);
  const working = pending.some((t) => t.status !== "failed");
  const failed = pending.filter((t) => t.status === "failed");
  const dur0 = peaks?.duration_s ?? base.duration_s ?? dur;

  // pointer: drag across the lanes to select; drag a vocal clip up or down to move it to another lane
  const barAt = (clientX: number, el: HTMLElement) => {
    const r = el.getBoundingClientRect();
    return Math.max(1, Math.min(total, Math.floor((clientX - r.left - HEAD) / barW) + 1));
  };
  const laneAt = (x: number, y: number) => (document.elementFromPoint(x, y) as HTMLElement | null)?.closest<HTMLElement>("[data-lane]")?.dataset.lane ?? null;
  const selectRange = (a: number, b: number) => {
    let lo = Math.min(a, b);
    let hi = Math.max(a, b);
    if (snap === "section") {
      lo = firsts[secIndexAt(lo)];
      const j = secIndexAt(hi);
      hi = firsts[j] + arrangement.sections[j].bars - 1;
    }
    setStart(lo);
    setEnd(hi);
    setAnchor(null);
  };
  const onDown = (e: React.PointerEvent<HTMLDivElement>) => {
    const t = e.target as HTMLElement;
    const lane = t.closest<HTMLElement>(".tl-lane")?.dataset.lane;
    if (e.button !== 0 || !lane || t.closest("button, input, a")) return;
    const bar = barAt(e.clientX, e.currentTarget);
    const onClip = !!t.closest(".clip");
    const movable = vocalIds.includes(lane as VocalLane) && onClip && inSel(bar) && !!base.lanes?.[lane];
    if (e.shiftKey) {
      selectRange(shown.start, bar);
      return;
    }
    dragRef.current = { mode: movable ? "maybe-move" : "sel", bar, x: e.clientX, y: e.clientY, lane };
    e.currentTarget.setPointerCapture(e.pointerId);
    if (!movable) selectRange(bar, bar);
  };
  const onMoveP = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current;
    if (!d) return;
    if (d.mode === "maybe-move") {
      const dx = Math.abs(e.clientX - d.x);
      const dy = Math.abs(e.clientY - d.y);
      if (dy > 14 && dy > dx) d.mode = "move";
      else if (dx > 6) {
        d.mode = "sel";
        selectRange(d.bar, d.bar);
      } else return;
    }
    if (d.mode === "move") {
      const to = laneAt(e.clientX, e.clientY);
      setGhost({ lane: d.lane, to: to && vocalIds.includes(to as VocalLane) && to !== d.lane ? to : null });
      return;
    }
    selectRange(d.bar, barAt(e.clientX, e.currentTarget));
  };
  const onUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current;
    dragRef.current = null;
    if (!d) return;
    if (d.mode === "maybe-move") selectRange(d.bar, d.bar);
    if (d.mode === "move") {
      const to = laneAt(e.clientX, e.clientY);
      setGhost(null);
      if (to && to !== d.lane && vocalIds.includes(to as VocalLane)) setMoveAsk({ from: d.lane as VocalLane, to: to as VocalLane });
    }
  };
  const onContext = (e: React.MouseEvent<HTMLDivElement>) => {
    const t = e.target as HTMLElement;
    const lane = t.closest<HTMLElement>(".tl-lane")?.dataset.lane ?? null;
    if (!lane) return;
    e.preventDefault();
    const bar = barAt(e.clientX, e.currentTarget);
    if (!inSel(bar)) selectRange(bar, bar);
    setMenu({ x: e.clientX, y: e.clientY, lane });
  };
  const openSwitch = (bar: number) => {
    setSw({ ...sw, bar: Math.max(2, Math.min(total, bar)) });
    setSwitchOpen(true);
  };
  const choose = (id: string) => {
    setPresetId(id);
    setTab("selection");
  };
  const menuItems = (): MenuItem[] => {
    const items: MenuItem[] = [
      { label: "Play selection", hint: "Space", onSelect: () => { seekS(selFromS); if (audioRef.current?.paused) playPause(); } },
      { label: loopSel ? "Stop looping the selection" : "Loop the selection", on: loopSel, onSelect: () => setLoopSel(!loopSel) },
    ];
    for (const g of GROUPS) {
      const list = studio.presets.filter((x) => groupOf(x) === g.name);
      if (list.length === 0) continue;
      items.push({ kind: "sep" }, { kind: "head", label: g.name });
      for (const x of list) items.push({ label: x.label, on: x.id === presetId, disabled: !x.available, onSelect: () => choose(x.id) });
    }
    items.push({ kind: "sep" }, { label: "Describe it…", onSelect: () => askRef.current?.focus() });
    const lane = menu?.lane;
    if (lane && vocalIds.includes(lane as VocalLane) && base.lanes?.[lane]) {
      for (const to of vocalIds.filter((x) => x !== lane))
        items.push({ label: `Move ${laneName(lane, meta)} to ${laneName(to, meta)}`, disabled: p.busy, onSelect: () => setMoveAsk({ from: lane as VocalLane, to }) });
    }
    const si = secIndexAt(shown.start);
    items.push(
      { label: `Beat switch from bar ${Math.max(2, shown.start)}…`, disabled: p.busy, onSelect: () => openSwitch(shown.start) },
      { label: `Add a section after the ${sectionLabel(arrangement.sections[si], meta)}…`, disabled: p.busy, onSelect: () => setAdding({ after: si, from: si, fresh: true }) },
      { kind: "sep" },
      { label: `Select the whole ${sectionLabel(arrangement.sections[si], meta)}`, onSelect: () => { setStart(firsts[si]); setEnd(firsts[si] + arrangement.sections[si].bars - 1); } },
    );
    return items;
  };

  const pendingText = (t: Take) =>
    t.edit?.kind === "rearrange"
      ? `smoothing the joins… ${t.edit.steps_done ?? 0}/${t.edit.steps_total ?? "?"}`
      : t.edit?.kind === "import_vocals"
        ? "bringing in the vocals…"
        : t.status === "queued"
          ? "waiting…"
          : t.status === "processing"
            ? "splicing it in…"
            : t.edit?.kind === "vocal"
              ? `singing… ${t.edit.steps_done ?? 0}/${t.edit.steps_total ?? "?"}`
              : t.edit?.kind === "beat_switch"
                ? "making the new beat…"
                : "repainting…";

  // ---- the timeline ----
  const W = total * barW;
  const clipRow = (lane: string, h: number) => {
    const muted = (base.muted ?? []).includes(lane);
    const has = !!base.lanes?.[lane];
    return (
      <div className="tl-lane" data-lane={lane} style={{ width: W, height: h }}>
        {has &&
          arrangement.sections.map((s, i) => {
            const a = firsts[i];
            const b = a + s.bars - 1;
            const hit = shown.start <= b && shown.end >= a;
            const state = muted ? "muted" : hit ? (changing.includes(lane) ? "target" : "dim") : "";
            const moving = ghost && ghost.lane === lane && hit;
            return (
              <div
                key={`${s.id}-${i}`}
                className={`clip ${state} ${moving ? "lifted" : ""}`}
                style={{ left: (a - 1) * barW, width: s.bars * barW, ["--c" as string]: laneColor(lane) }}
              >
                <span className="clip-name">{laneName(lane, meta)}</span>
                <Wave values={peaks?.lanes[lane]} color={laneColor(lane)} from={barFrac(map, p.bpm, a, dur0)} to={barFrac(map, p.bpm, b + 1, dur0)} />
              </div>
            );
          })}
        {ghost?.to === lane && (
          <div className="clip ghost" style={{ left: (shown.start - 1) * barW, width: (shown.end - shown.start + 1) * barW, ["--c" as string]: laneColor(ghost.lane) }}>
            <span className="clip-name">
              Move bars {shown.start}–{shown.end} here
            </span>
          </div>
        )}
      </div>
    );
  };
  const head = (lane: string, h: number, inGroup = false) => {
    const db = plan.levels[lane as AnyLane] ?? 0;
    const can = targetable(lane);
    const on = changing.includes(lane);
    return (
      <div className={`tl-head ${inGroup ? "in-group" : ""}`} style={{ height: h }}>
        <span className="tl-color" style={{ background: laneColor(lane) }} />
        <div className="tl-name">
          <span>{laneName(lane, meta)}</span>
          <label className="tl-level" title={`${laneName(lane, meta)} level, ${db > 0 ? "+" : ""}${db} dB`}>
            <input type="range" aria-label={`${laneName(lane, meta)} level`} min={-24} max={12} value={db} onChange={(e) => setLevel(lane, Number(e.target.value))} />
            <span>{db > 0 ? "+" : ""}{db}</span>
          </label>
        </div>
        <button
          type="button"
          className={`tl-target ${on ? "on" : ""}`}
          aria-pressed={on}
          aria-label={`Change ${laneName(lane, meta)}`}
          title={can ? `Include ${laneName(lane, meta)} in the edit` : on ? `${preset.label} changes this track` : `${preset.label} does not change this track`}
          disabled={!can}
          onClick={() => target(lane)}
        >
          <Icon name="target" size={14} />
        </button>
      </div>
    );
  };
  const row = (left: React.ReactNode, right: React.ReactNode, cls = "") => (
    <div className={`tl-row ${cls}`}>
      {left}
      {right}
    </div>
  );
  const ticks = Array.from({ length: total }, (_, i) => i + 1);
  const every = barW >= 40 ? 1 : barW >= 22 ? 2 : 4;
  const timeline = (
    <div className="tl-scroll" ref={gridRef}>
      <div className="tl" style={{ width: HEAD + W, ["--bw" as string]: `${barW}px`, ["--head" as string]: `${HEAD}px` }} onPointerDown={onDown} onPointerMove={onMoveP} onPointerUp={onUp} onPointerCancel={() => { dragRef.current = null; setGhost(null); }} onContextMenu={onContext}>
        {row(
          <div className="tl-head tl-rhead">Bar</div>,
          <div className="tl-ruler" style={{ width: W }}>
            {ticks.map((b) => (
              <button
                type="button"
                key={b}
                className={`tick ${(b - 1) % 4 === 0 ? "phrase" : ""}`}
                style={{ left: (b - 1) * barW, width: barW }}
                aria-label={`Play from bar ${b}`}
                title={`Play from bar ${b}. Right-click: beat switch here`}
                onClick={() => {
                  seekBar(b);
                  if (audioRef.current?.paused) playPause();
                }}
                onContextMenu={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  if (b > 1) openSwitch(b);
                }}
              >
                {(b - 1) % every === 0 ? b : ""}
              </button>
            ))}
            {switches.map((b) => (
              <span key={b} className="pin" style={{ left: (b - 1) * barW }} title={`The beat switches at bar ${b}`}>
                <Icon name="bolt" size={11} />
              </span>
            ))}
          </div>,
          "r-ruler",
        )}
        {row(
          <div className="tl-head tl-rhead">Sections</div>,
          <div className="tl-sections" style={{ width: W }}>
            <SectionStrip
              meta={meta}
              sections={arrangement.sections}
              barW={barW}
              busy={p.busy}
              smoothByDefault={!p.imported}
              orderSlot={orderSlot}
              onPick={pick}
              onSaveMap={async (sections) => {
                setNote(null);
                try {
                  const s = await api.setSections(p.songId, base.id, sections);
                  p.onSong(s.takes);
                } catch (e) {
                  p.onError(e);
                  throw e;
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
              onAdd={(after) => setAdding({ after, from: Math.max(0, after), fresh: true })}
              onRemove={setRemoving}
            />
          </div>,
          "r-sections",
        )}
        {row(
          <div className="tl-head tl-rhead">Events</div>,
          <div className="tl-events" style={{ width: W }}>
            {plan.events.map((ev) => {
              const [s, t] = span(ev);
              return (
                <button
                  type="button"
                  key={ev.id}
                  className={`ev t-${ev.type}`}
                  style={{ left: (Math.max(0, s) / 4) * barW, width: Math.max(((Math.min(t, total * 4) - Math.max(0, s)) / 4) * barW, 8) }}
                  title={`${summary(ev, meta)} · bar ${ev.bar}. Events are set in Arrange.`}
                  onClick={() => p.onGoArrange?.()}
                >
                  {summary(ev, meta)}
                </button>
              );
            })}
          </div>,
          "r-events",
        )}
        {beatRows.map((l) => (
          <div key={l} className="tl-row">
            {head(l, BEAT_H)}
            {clipRow(l, BEAT_H)}
          </div>
        ))}
        {row(
          <div className="tl-head tl-group">
            <span>Vocals</span>
            <VocalsSwitch songId={p.songId} base={base} working={working} onSong={p.onSong} onError={p.onError} compact />
          </div>,
          <div className="tl-groupline" style={{ width: W }} />,
          "r-group",
        )}
        {vocalIds.map((l) => (
          <div key={l}>
            <div className="tl-row">
              {head(l, VOX_H, true)}
              {clipRow(l, VOX_H)}
            </div>
            {l === "lead" && (
              <div className="tl-row r-lyrics">
                <div className="tl-head in-group tl-rhead">
                  <Icon name="text" size={12} /> Lyrics
                </div>
                <div className="tl-lyrics" style={{ width: W }}>
                  {arrangement.sections.map((s, i) => {
                    const words = (lyricsNow[s.id] ?? "").split("\n")[0];
                    return (
                      <button
                        type="button"
                        key={`${s.id}-${i}`}
                        className="lyr-chip"
                        style={{ left: (firsts[i] - 1) * barW, width: s.bars * barW }}
                        title="Edit the lyrics"
                        onClick={() => setTab("vocals")}
                      >
                        {words || <span className="muted">no lead</span>}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        ))}
        <div className="tl-sel" style={{ left: HEAD + (shown.start - 1) * barW, width: (shown.end - shown.start + 1) * barW }} aria-hidden>
          <span>
            {shown.start === shown.end ? shown.start : `${shown.start}–${shown.end}`}
          </span>
        </div>
        {pending
          .filter((t) => t.status !== "failed" && t.edit)
          .map((t) => (
            <div
              key={t.id}
              className="tl-busy"
              style={{ left: HEAD + ((t.edit?.start_bar ?? 1) - 1) * barW, width: Math.max(1, (t.edit?.end_bar ?? 1) - (t.edit?.start_bar ?? 1) + 1) * barW }}
              aria-hidden
            >
              <span>
                {t.edit?.label}: {pendingText(t)}
              </span>
            </div>
          ))}
        {showHead && <span className="tl-head-line" style={{ left: HEAD + (curBar - 1) * barW }} aria-hidden />}
      </div>
    </div>
  );

  // ---- the inspector ----
  const groups = GROUPS.map((g) => ({ ...g, list: studio.presets.filter((x) => groupOf(x) === g.name) }));
  const selectionTab = (
    <div className="insp-body">
      <div className="insp-sel">
        <div>
          <strong>{shown.start === shown.end ? `Bar ${shown.start}` : `Bars ${shown.start}–${shown.end}`}</strong>
          <span className="muted small"> {selSec ? sectionLabel(selSec, meta) : ""} · {shown.end - shown.start + 1} bar{shown.end > shown.start ? "s" : ""}</span>
        </div>
        <div className="row tight">
          <Field label="From bar" info={HELP.fromBar}>
            <input type="number" aria-label="From bar" min={1} max={total} value={start} onChange={(e) => { setStart(Math.max(1, Math.min(total, Number(e.target.value) || 1))); setAnchor(null); }} />
          </Field>
          <Field label="To bar" info={HELP.toBar}>
            <input type="number" aria-label="To bar" min={start} max={total} value={end} onChange={(e) => { setEnd(Math.max(start, Math.min(total, Number(e.target.value) || start))); setAnchor(null); }} />
          </Field>
        </div>
        <p className="muted small">
          Changes:{" "}
          {changing.length ? changing.map((l) => laneName(l, meta)).join(", ") : preset.job === "instrument" ? "a new instrument track" : "the arrangement"}
          {(preset.job === "repaint" || preset.job === "copy" || preset.job === "clear") && " · pick tracks with the target button on each track"}
        </p>
      </div>
      {groups.map((g) => (
        <div key={g.name} className="insp-group" role="group" aria-label={`${g.name} presets`}>
          <div className="insp-label">{g.name}</div>
          <div className="chips small-chips">
            {g.list.map((x) => (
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
        </div>
      ))}
      <div className="insp-preset">
        <div className="head">
          <strong>{preset.label}</strong>
          <Info about="the presets" text={[HELP.change, ...studio.presets.map((x) => `${x.label}. ${x.help}`)].join("\n")} />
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
        {preset.job === "repaint" && preset.id !== "free_text" && (
          <Field label="Add to the request" hint="optional" info={HELP.describe}>
            <textarea rows={2} aria-label="Add to the request" value={prompt} placeholder="e.g. more swing, less busy" onChange={(e) => setPrompt(e.target.value)} />
          </Field>
        )}
        {preset.id === "free_text" && (
          <Field label="Describe the change" hint="required" info={HELP.describe}>
            <textarea rows={2} aria-label="Describe the change" value={prompt} placeholder="e.g. darker 808, more space in the drums" onChange={(e) => setPrompt(e.target.value)} />
          </Field>
        )}
        {preset.job === "vocal" && (
          <p className="muted small">
            Every section the selection touches is made again for this layer, over the beat{preset.layer !== "lead" ? " and the lead" : ""}, in the song's one voice.
          </p>
        )}
        {preset.job === "instrument" && (
          <>
            <Field label="Instrument" info={HELP.instrument} hint="it goes on a track of its own">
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
      </div>
      <div className="insp-foot">
        <button type="button" className="primary big" disabled={typeof region === "string" || p.busy} onClick={() => void apply()}>
          {p.busy && (preset.job === "repaint" || preset.job === "vocal" || preset.job === "instrument") ? "Applying…" : applyLabel}
        </button>
        <p className="muted small">Applies in place. Undo in the transport takes it back.</p>
      </div>
    </div>
  );

  const switchForm = (
    <>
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
      <button
        type="button"
        className="primary"
        disabled={p.busy || (!sw.subgenre && !sw.bpm && !sw.key_root && !sw.key_colour)}
        onClick={() => {
          setSwitchOpen(false);
          void doSwitch();
        }}
      >
        Switch the beat at bar {sw.bar}
      </button>
    </>
  );

  const historyList = (
    <>
      <div className="history hist" aria-label="History">
        {history.map((t, i) => (
          <span key={t.id} className={`hist-card ${t.id === base.id ? "now" : ""}`}>
            {i > 0 && (
              <span className="hist-arrow" aria-hidden>
                <Icon name="chev" size={12} />
              </span>
            )}
            <strong>{t.edit ? `${t.edit.label} ${t.edit.start_bar}–${t.edit.end_bar}` : `Take ${t.number}`}</strong>
            <small className="muted">{t.id === base.id ? "now" : t.edit ? "edit" : "the song take"}</small>
          </span>
        ))}
      </div>
      {pending.length > 0 && (
        <div className="hist">
          {pending.map((t) => (
            <span key={t.id} className={`hist-card run ${t.status}`}>
              <strong>{t.edit?.label}</strong>
              <small className="muted">{t.status === "failed" ? `failed: ${t.error}` : `${spanText(t)} · ${pendingText(t)}`}</small>
            </span>
          ))}
        </div>
      )}
      {base.edit && <EditNotes t={base} />}
    </>
  );

  const songTab = (
    <div className="insp-body">
      <section className="insp-block">
        <div className="row-head">
          <Head title="Song" info={HELP.versionToEdit} />
        </div>
        {tips.length > 1 && (
          <select aria-label="Song take to edit" value={base.id} onChange={(e) => setRootId(e.target.value)}>
            {tips.map((t) => (
              <option key={t.id} value={t.id}>
                {songName(t)}
              </option>
            ))}
          </select>
        )}
        <p className="muted small">{songName(base)}. Every edit applies in place; History shows them and Undo takes the last one back.</p>
      </section>
      <section className="insp-block">
        <Head title="Beat switch" info={HELP.beatSwitch} />
        {switchForm}
      </section>
      {hasVocalLanes && (
        <section className="insp-block">
          <Head title="Move vocals between lanes" info={HELP.moveVocals} />
          <p className="muted small">
            Moves what is in the selected bars ({regionText}) from one vocal lane to another, no AI. Dragging a vocal clip up or down does the same.
          </p>
          <div className="row">
            <Field label="From" info={HELP.moveFrom}>
              <select aria-label="Move from lane" value={moveFrom} onChange={(e) => setMoveFrom(e.target.value as VocalLane)}>
                {vocalIds.filter((l) => base.lanes?.[l]).map((l) => (
                  <option key={l} value={l}>{laneName(l, meta)}</option>
                ))}
              </select>
            </Field>
            <Field label="To" info={HELP.moveTo}>
              <select aria-label="Move to lane" value={moveTo} onChange={(e) => setMoveTo(e.target.value as VocalLane)}>
                {vocalIds.map((l) => (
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
    </div>
  );

  return (
    <div className="stage studio">
      <div className="toolbar transport" role="group" aria-label="Song player">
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
          <button type="button" className="t-play" aria-label={playing ? "Pause song" : "Play song"} title={`${playing ? "Pause" : "Play"} (Space)`} onClick={playPause}>
            <Icon name={playing ? "pause" : "play"} size={18} />
          </button>
          <button type="button" aria-label="Forward one bar" title="Forward one bar (→)" onClick={fwdBar}>
            <Icon name="fwd" />
          </button>
          <button type="button" aria-label="Next section" title="Next section (Shift+→)" onClick={nextSection}>
            <Icon name="next" />
          </button>
          <button type="button" className={`t-loop ${loopSel ? "on" : ""}`} aria-pressed={loopSel} aria-label={`Loop ${regionText}`} title={`Loop ${regionText}`} onClick={() => setLoopSel(!loopSel)}>
            <Icon name="loop" />
          </button>
        </div>
        <div className="lcd" aria-live="off">
          <div className="lcd-bar">
            <span>Bar</span>
            <strong>{Math.floor(curBar)}</strong>
          </div>
          <div>
            <span>Time</span>
            <strong>
              {clock(pos)} / {clock(dur)}
            </strong>
          </div>
          <div>
            <span>Tempo</span>
            <strong>{Math.round(base.tempo_map?.slice().reverse().find(([b]) => b <= curBar)?.[1] ?? p.bpm)}</strong>
          </div>
          {p.keyName && (
            <div>
              <span>Key</span>
              <strong>{p.keyName}</strong>
            </div>
          )}
          <div className="lcd-where">
            <span>Section</span>
            <strong>{hereLabel}</strong>
          </div>
        </div>
        <input type="range" className="t-seek" aria-label="Position in the song" min={0} max={dur || 0} step={0.01} value={Math.min(pos, dur || 0)} onChange={(e) => seekS(Number(e.target.value))} />
        <div className="t-snap">
          <span className="muted small">Snap</span>
          <Seg
            value={snap}
            options={[
              { id: "section", label: "Sections" },
              { id: "bar", label: "Bars" },
            ]}
            onChange={(v) => {
              setSnap(v);
              setAnchor(null);
            }}
          />
          <Info about="selecting bars" text={HELP.selectBars} />
        </div>
        <div className="t-zoom">
          <button type="button" aria-label="Zoom out" title="Zoom out" onClick={fit.zoomOut}>
            <Icon name="zoomOut" />
          </button>
          <button type="button" aria-label="Zoom in" title="Zoom in" onClick={fit.zoomIn}>
            <Icon name="zoomIn" />
          </button>
          {!fit.fitted && (
            <button type="button" className="link small" onClick={fit.fit}>
              Fit
            </button>
          )}
        </div>
        <span className="spacer" />
        <button type="button" className="t-undo" disabled={!base.edit || p.busy} onClick={undo} title={base.edit ? `Undo ${base.edit.label}, ${spanText(base)}` : "Nothing to undo"}>
          <Icon name="undo" /> {base.edit ? `Undo ${base.edit.label}` : "Undo"}
        </button>
        <button type="button" className={`t-hist ${histOpen ? "on" : ""}`} aria-pressed={histOpen} onClick={() => setHistOpen(!histOpen)}>
          <Icon name="history" /> History
        </button>
      </div>

      {(working || failed.length > 0 || anchor !== null || note) && (
        <div className="notices" aria-live="polite">
          {note && (
            <p className="check ok small note-line">
              {note}{" "}
              <button type="button" className="link" onClick={() => setNote(null)}>
                OK
              </button>
            </p>
          )}
          {pending.map((t) => (
            <div key={t.id} className={`pending ${t.status}`}>
              <p className="small">
                {t.status === "failed" ? (
                  <span className="bad">
                    {t.edit?.label} failed: {t.error}
                  </span>
                ) : (
                  <>
                    <strong>{t.edit?.label}</strong>, {spanText(t)}: {pendingText(t)}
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
          {anchor !== null && <p className="muted small">Tap the last bar of the selection.</p>}
        </div>
      )}
      <div ref={setOrderSlot} className="order-slot" />

      <div className="stage-body">
        <div className="tl-wrap" ref={fit.ref}>
          {timeline}
          {histOpen && (
            <div className="drawer" role="region" aria-label="History of edits">
              <div className="row-head">
                <Head title="History" info={HELP.versionToEdit} />
                <span className="muted small">{songName(base)}</span>
                <span className="spacer" />
                <button type="button" className="link" onClick={() => setHistOpen(false)}>
                  Close
                </button>
              </div>
              {historyList}
            </div>
          )}
        </div>
        <aside className="inspector" aria-label="Inspector">
          <div className="insp-tabs" role="tablist" aria-label="Inspector">
            {(
              [
                ["selection", "Selection"],
                ["vocals", "Vocals"],
                ["song", "Song"],
              ] as [Tab, string][]
            ).map(([id, label]) => (
              <button key={id} type="button" role="tab" aria-selected={tab === id} className={tab === id ? "on" : ""} onClick={() => setTab(id)}>
                {label}
              </button>
            ))}
          </div>
          {tab === "selection" && selectionTab}
          {tab === "vocals" && (
            <div className="insp-body">
              <StudioVocals songId={p.songId} meta={meta} base={base} sections={arrangement.sections} busy={p.busy} working={working} onSong={p.onSong} onError={p.onError} />
              <BringInVocals songId={p.songId} meta={meta} base={base} total={total} assets={p.assets} busy={p.busy} working={working} onUpload={p.onUpload} onSong={p.onSong} onError={p.onError} />
            </div>
          )}
          {tab === "song" && songTab}
        </aside>
      </div>

      <form
        className="promptbar"
        onSubmit={(e) => {
          e.preventDefault();
          const text = ask.trim();
          const free = studio.presets.find((x) => x.id === "free_text");
          if (!text || !free) return;
          void apply({ preset: free, prompt: text });
        }}
      >
        <label htmlFor="describe-it">Describe it</label>
        <input
          id="describe-it"
          ref={askRef}
          type="text"
          maxLength={500}
          value={ask}
          placeholder={`Describe a change to ${regionText}…`}
          onChange={(e) => setAsk(e.target.value)}
        />
        <button type="submit" className="primary" disabled={p.busy || !ask.trim()}>
          <Icon name="send" size={14} /> Repaint
        </button>
      </form>

      {menu && <ContextMenu x={menu.x} y={menu.y} label="Selection actions" items={menuItems()} onClose={() => setMenu(null)} />}
      {switchOpen && (
        <Dialog title={`Beat switch from bar ${sw.bar}`} onClose={() => setSwitchOpen(false)}>
          {switchForm}
        </Dialog>
      )}
      {moveAsk && (
        <Dialog title="Move vocals" onClose={() => setMoveAsk(null)}>
          <p>
            Move what is on <strong>{laneName(moveAsk.from, meta)}</strong> in {regionText} to <strong>{laneName(moveAsk.to, meta)}</strong>? No AI; Undo takes it back.
          </p>
          <div className="actions">
            <button
              type="button"
              className="primary"
              disabled={p.busy}
              onClick={() => {
                const m = moveAsk;
                setMoveAsk(null);
                void doMove(m.from, m.to);
              }}
            >
              Move {regionText}
            </button>
            <button type="button" onClick={() => setMoveAsk(null)}>
              Cancel
            </button>
          </div>
        </Dialog>
      )}
      {adding && (
        <Dialog title={`Add a section ${addedWhere}`} onClose={() => setAdding(null)}>
          <div className="add-section" role="group" aria-label="Add a section">
            <p className="small">
              The song gets {addedBars} bars longer ({total} → {total + addedBars}).
            </p>
            <div className="row">
              <Field label="Like" info={HELP.addSection}>
                <select aria-label="Section to model it on" value={adding.from} onChange={(e) => setAdding({ ...adding, from: Number(e.target.value) })}>
                  {arrangement.sections.map((s, k) => (
                    <option key={`${s.id}-${k}`} value={k}>
                      {sectionLabel(s, meta)}, bars {firsts[k]}–{firsts[k] + s.bars - 1} ({s.bars} bars)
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
        </Dialog>
      )}
      {removing !== null && arrangement.sections[removing] && (
        <Confirm title="Remove this section?" yes="Remove" onYes={() => void removeSection(removing)} onNo={() => setRemoving(null)}>
          <p>
            The <strong>{sectionWhat(removing)}</strong> comes out of the song, which gets {arrangement.sections[removing].bars} bars
            shorter ({total} → {total - arrangement.sections[removing].bars}).{" "}
            {p.imported ? "The two sides are joined with a short crossfade." : "The join is smoothed."}
          </p>
          <p className="muted">Undo in the transport brings it back.</p>
        </Confirm>
      )}
    </div>
  );
}
