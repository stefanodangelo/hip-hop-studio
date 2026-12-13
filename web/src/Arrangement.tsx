import { useRef } from "react";
import { Field, Info, Seg } from "./controls";
import { HELP } from "./help";
import type { ArrEvent, Arrangement as Arr, Asset, EventType, Lane, Meta, SectionVocals } from "./types";

export const BEATS = 4;

export const newId = () => Math.random().toString(16).slice(2, 10).padEnd(8, "0");

export const emptyVocals = (): SectionVocals => ({
  lead: { on: false, lyrics: "", delivery: "flow", same_as: null },
  adlibs: { on: false, cue: "", density: "sparse", delivery: "hype", same_as: null },
  vocalisms: { on: false, kind: "ooh", delivery: "dry", same_as: null },
});

const LENGTH_LABEL: Record<number, string> = { 2: "½ bar", 4: "1 bar", 8: "2 bars" };

export function makeEvent(type: EventType, bar: number, asset: string | null): ArrEvent {
  const base: ArrEvent = {
    id: newId(),
    type,
    bar,
    beat: 1,
    length_beats: null,
    length_bars: null,
    direction: null,
    cutoff_hz: 400,
    keep_808: false,
    riser_kind: "riser",
    stems: ["drums", "music"],
    asset: null,
    gain_db: -6,
  };
  if (type === "beat_stop") base.length_beats = 4;
  if (type === "only_808" || type === "riser") base.length_bars = 1;
  if (type === "filter") {
    base.length_bars = 4;
    base.direction = "in";
  }
  if (type === "producer_tag") base.asset = asset;
  return base;
}

/** Start and end in absolute beats, the same rules as the backend. */
export function span(e: ArrEvent): [number, number] {
  const s = (e.bar - 1) * BEATS + (e.beat - 1);
  switch (e.type) {
    case "beat_stop":
      return [s, s + (e.length_beats ?? 4)];
    case "drop_out":
      return [s, s + BEATS];
    case "only_808":
    case "filter":
      return [s, s + (e.length_bars ?? 1) * BEATS];
    case "riser":
      return [s - (e.length_bars ?? 1) * BEATS, s];
    default:
      return [s, s + 1];
  }
}

export function lanesOf(e: ArrEvent, meta: Meta): Lane[] {
  if (e.type === "beat_stop") return e.stems;
  return meta.arrangement.events.find((i) => i.id === e.type)?.lanes ?? ["music"];
}

export function summary(e: ArrEvent, meta: Meta): string {
  const label = meta.arrangement.events.find((i) => i.id === e.type)?.label ?? e.type;
  switch (e.type) {
    case "beat_stop":
      return `${label} · ${LENGTH_LABEL[e.length_beats ?? 4]}`;
    case "filter":
      return `${label} ${e.direction} · ${e.length_bars} bar${(e.length_bars ?? 1) > 1 ? "s" : ""}`;
    case "only_808":
      return `${label} · ${e.length_bars} bar${(e.length_bars ?? 1) > 1 ? "s" : ""}`;
    case "riser":
      return e.riser_kind === "riser" ? label : "Reverse cymbal";
    default:
      return label;
  }
}

/** The event picked on the timeline, with everything about it. */
export function EventEditor({
  sel,
  arrangement,
  meta,
  assets,
  onChange,
  onDone,
  onUpload,
}: {
  sel: ArrEvent;
  arrangement: Arr;
  meta: Meta;
  assets: Asset[];
  onChange: (a: Arr) => void;
  onDone: () => void;
  onUpload: (f: File) => Promise<void>;
}) {
  const fileRef = useRef<HTMLInputElement>(null);
  const info = meta.arrangement;
  const total = arrangement.sections.reduce((n, s) => n + s.bars, 0);
  const setEvent = (id: string, patch: Partial<ArrEvent>) =>
    onChange({ ...arrangement, events: arrangement.events.map((e) => (e.id === id ? { ...e, ...patch } : e)) });
  const removeEvent = (id: string) => {
    onChange({ ...arrangement, events: arrangement.events.filter((e) => e.id !== id) });
    onDone();
  };
  return (
<div className="evpanel" role="group" aria-label="Edit event">
            <div className="row-head">
              <div className="head">
                <strong>{summary(sel, meta)}</strong>
                <Info about="this event" text={info.events.find((i) => i.id === sel.type)?.help ?? HELP.events} />
              </div>
              <button type="button" className="link danger" onClick={() => removeEvent(sel.id)}>
                Delete event
              </button>
            </div>
            <div className="row">
              <Field label={sel.type === "riser" ? "Ends on bar" : "Bar"} info={HELP.eventBar}>
                <input
                  type="number"
                  aria-label="Event bar"
                  min={1}
                  max={total}
                  value={sel.bar}
                  onChange={(e) => setEvent(sel.id, { bar: Math.max(1, Number(e.target.value) || 1) })}
                />
              </Field>
              {sel.type === "beat_stop" && (
                <Field label="Starts on beat" info={HELP.stopBeat}>
                  <Seg
                    value={sel.beat}
                    options={[1, 2, 3, 4].map((b) => ({ id: b, label: String(b) }))}
                    onChange={(beat) => setEvent(sel.id, { beat })}
                  />
                </Field>
              )}
            </div>
            {sel.type === "beat_stop" && (
              <>
                <Field label="Length" info={HELP.stopLength}>
                  <Seg
                    value={sel.length_beats ?? 4}
                    options={info.stop_lengths.map((n) => ({ id: n, label: LENGTH_LABEL[n] ?? `${n} beats` }))}
                    onChange={(length_beats) => setEvent(sel.id, { length_beats })}
                  />
                </Field>
                <Field label="Mutes" info={HELP.stopMutes}>
                  <div className="chips">
                    {info.lanes.map((l) => (
                      <button
                        key={l.id}
                        type="button"
                        aria-pressed={sel.stems.includes(l.id)}
                        className={sel.stems.includes(l.id) ? "on" : ""}
                        onClick={() => {
                          const next = sel.stems.includes(l.id)
                            ? sel.stems.filter((x) => x !== l.id)
                            : [...sel.stems, l.id];
                          if (next.length > 0) setEvent(sel.id, { stems: next });
                        }}
                      >
                        {l.label}
                      </button>
                    ))}
                  </div>
                </Field>
              </>
            )}
            {sel.type === "drop_out" && (
              <label className="check-row">
                <input
                  type="checkbox"
                  checked={sel.keep_808}
                  onChange={(e) => setEvent(sel.id, { keep_808: e.target.checked })}
                />{" "}
                Keep the kick and 808
              </label>
            )}
            {(sel.type === "only_808" || sel.type === "filter" || sel.type === "riser") && (
              <Field label="Length in bars" info={HELP.eventBars}>
                <input
                  type="number"
                  aria-label="Length in bars"
                  min={1}
                  max={16}
                  value={sel.length_bars ?? 1}
                  onChange={(e) => setEvent(sel.id, { length_bars: Math.max(1, Math.min(16, Number(e.target.value) || 1)) })}
                />
              </Field>
            )}
            {sel.type === "filter" && (
              <div className="row">
                <Field label="Direction" info={HELP.filterDirection}>
                  <Seg
                    value={sel.direction ?? "in"}
                    options={[
                      { id: "in", label: "Opens (in)" },
                      { id: "out", label: "Closes (out)" },
                    ]}
                    onChange={(direction) => setEvent(sel.id, { direction })}
                  />
                </Field>
                <Field label="Closed at" info={HELP.filterCutoff} hint="Hz">
                  <input
                    type="number"
                    aria-label="Closed cutoff in Hz"
                    min={100}
                    max={4000}
                    step={50}
                    value={sel.cutoff_hz}
                    onChange={(e) => setEvent(sel.id, { cutoff_hz: Math.max(100, Math.min(4000, Number(e.target.value) || 400)) })}
                  />
                </Field>
              </div>
            )}
            {sel.type === "riser" && (
              <Field label="Sound" info={HELP.riserSound}>
                <Seg
                  value={sel.riser_kind}
                  options={[
                    { id: "riser", label: "Riser" },
                    { id: "reverse_cymbal", label: "Reverse cymbal" },
                  ]}
                  onChange={(riser_kind) => setEvent(sel.id, { riser_kind })}
                />
              </Field>
            )}
            {sel.type === "producer_tag" && (
              <>
                <Field label="Tag file" info={HELP.tagFile} hint="up to 30 s">
                  <div className="row">
                    <select
                      aria-label="Tag file"
                      value={sel.asset ?? ""}
                      onChange={(e) => setEvent(sel.id, { asset: e.target.value || null })}
                    >
                      <option value="">Choose a file…</option>
                      {assets.filter((a) => a.kind !== "vocal").map((a) => (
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
                      aria-label="Upload a tag"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        e.target.value = "";
                        if (f) void onUpload(f).then(() => undefined);
                      }}
                    />
                  </div>
                </Field>
                <Field label="Level" info={HELP.tagLevel} hint={`${sel.gain_db} dB`}>
                  <input
                    type="range"
                    min={-30}
                    max={6}
                    value={sel.gain_db}
                    onChange={(e) => setEvent(sel.id, { gain_db: Number(e.target.value) })}
                  />
                </Field>
              </>
            )}
            <button type="button" className="link" onClick={onDone}>
              Done
            </button>
          </div>
  );
}

/** A bar picked on an event lane: what can go there. */
export function AddEvent({ bar, arrangement, meta, assets, onChange, onAdded, onCancel }: {
  bar: number;
  arrangement: Arr;
  meta: Meta;
  assets: Asset[];
  onChange: (a: Arr) => void;
  onAdded: (id: string) => void;
  onCancel: () => void;
}) {
  const info = meta.arrangement;
  let b = 1;
  let kind = "";
  for (const s of arrangement.sections) {
    if (bar < b + s.bars) {
      kind = info.section_kinds.find((k) => k.id === s.kind)?.label ?? s.kind;
      break;
    }
    b += s.bars;
  }
  const add = (type: EventType) => {
    const e = makeEvent(type, bar, assets.find((a) => a.kind !== "vocal")?.name ?? null);
    onChange({ ...arrangement, events: [...arrangement.events, e] });
    onAdded(e.id);
  };
  return (
    <div className="evpanel" role="group" aria-label={`Add an event at bar ${bar}`}>
      <p>
        <strong>Bar {bar}</strong>
        <span className="muted small"> {kind}. Add an event here:</span>
      </p>
      <div className="chips">
        {info.events.map((ev) => (
          <button key={ev.id} type="button" disabled={!ev.supported} title={ev.supported ? ev.help : `${ev.help} Arrives in ${ev.release}.`} onClick={() => add(ev.id)}>
            {ev.label}
            {!ev.supported ? ` (${ev.release})` : ""}
          </button>
        ))}
      </div>
      <button type="button" className="link" onClick={onCancel}>
        Cancel
      </button>
    </div>
  );
}
