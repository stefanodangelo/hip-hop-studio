import { useRef, useState } from "react";
import { Field, Head, Info, Seg } from "./controls";
import { HELP } from "./help";
import type { ArrEvent, Arrangement as Arr, Asset, EventType, Lane, Meta, Section, SectionVocals } from "./types";

const BAR_W = 30;
const BEATS = 4;

const newId = () => Math.random().toString(16).slice(2, 10).padEnd(8, "0");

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

function lanesOf(e: ArrEvent, meta: Meta): Lane[] {
  if (e.type === "beat_stop") return e.stems;
  return meta.arrangement.events.find((i) => i.id === e.type)?.lanes ?? ["music"];
}

function summary(e: ArrEvent, meta: Meta): string {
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

type Props = {
  arrangement: Arr;
  meta: Meta;
  assets: Asset[];
  bpm: number;
  playheadBar: number | null;
  onChange: (a: Arr) => void;
  onUpload: (f: File) => Promise<void>;
};

export default function ArrangementEditor({
  arrangement,
  meta,
  assets,
  bpm,
  playheadBar,
  onChange,
  onUpload,
}: Props) {
  const [pickBar, setPickBar] = useState<number | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const total = arrangement.sections.reduce((n, s) => n + s.bars, 0);
  const info = meta.arrangement;
  const sel = arrangement.events.find((e) => e.id === selected) ?? null;
  const secs = (bar: number) => {
    let b = 1;
    for (const s of arrangement.sections) {
      if (bar < b + s.bars) return s;
      b += s.bars;
    }
    return null;
  };

  const setSections = (sections: Section[]) => onChange({ ...arrangement, sections });
  const setSection = (i: number, patch: Partial<Section>) =>
    setSections(arrangement.sections.map((s, j) => (j === i ? { ...s, ...patch } : s)));
  const move = (i: number, d: -1 | 1) => {
    const next = [...arrangement.sections];
    const j = i + d;
    if (j < 0 || j >= next.length) return;
    [next[i], next[j]] = [next[j], next[i]];
    setSections(next);
  };

  const setEvent = (id: string, patch: Partial<ArrEvent>) =>
    onChange({
      ...arrangement,
      events: arrangement.events.map((e) => (e.id === id ? { ...e, ...patch } : e)),
    });
  const addEvent = (type: EventType, bar: number) => {
    const e = makeEvent(type, bar, assets.find((a) => a.kind !== "vocal")?.name ?? null);
    onChange({ ...arrangement, events: [...arrangement.events, e] });
    setSelected(e.id);
    setPickBar(null);
  };
  const removeEvent = (id: string) => {
    onChange({ ...arrangement, events: arrangement.events.filter((e) => e.id !== id) });
    setSelected(null);
  };

  const applyTemplate = (id: string) => {
    const t = info.templates.find((x) => x.id === id);
    if (!t) return;
    if (
      arrangement.events.length > 0 &&
      !window.confirm("Changing the layout keeps your events where they are. Continue?")
    )
      return;
    onChange({
      ...arrangement,
      sections: t.arrangement.sections.map((s) => ({ ...s, id: newId() })),
    });
  };

  return (
    <div className="arr">
      <section className="panel">
        <div className="row-head">
          <Head title="Sections" info={HELP.sections} />
          <select
            aria-label="Start from a layout"
            value=""
            onChange={(e) => applyTemplate(e.target.value)}
          >
            <option value="">Start from a layout…</option>
            {info.templates.map((t) => (
              <option key={t.id} value={t.id}>
                {t.label}
              </option>
            ))}
          </select>
        </div>
        <ul className="sections">
          {arrangement.sections.map((s, i) => (
            <li key={s.id}>
              <select
                aria-label={`Section ${i + 1} type`}
                value={s.kind}
                onChange={(e) => setSection(i, { kind: e.target.value })}
              >
                {info.section_kinds.map((k) => (
                  <option key={k.id} value={k.id}>
                    {k.label}
                  </option>
                ))}
              </select>
              <input
                type="number"
                aria-label={`Section ${i + 1} bars`}
                min={1}
                max={64}
                value={s.bars}
                onChange={(e) => setSection(i, { bars: Math.max(1, Math.min(64, Number(e.target.value) || 1)) })}
              />
              <span className="muted small">bars</span>
              <button type="button" className="link" onClick={() => move(i, -1)} disabled={i === 0} aria-label="Move up">
                ↑
              </button>
              <button
                type="button"
                className="link"
                onClick={() => move(i, 1)}
                disabled={i === arrangement.sections.length - 1}
                aria-label="Move down"
              >
                ↓
              </button>
              <button
                type="button"
                className="link danger"
                onClick={() => setSections(arrangement.sections.filter((_, j) => j !== i))}
                aria-label={`Delete section ${i + 1}`}
              >
                ✕
              </button>
            </li>
          ))}
        </ul>
        <div className="row-head">
          <button
            type="button"
            onClick={() => setSections([...arrangement.sections, { id: newId(), kind: "verse", bars: 8, name: "", vocals: emptyVocals() }])}
          >
            + Section
          </button>
          <span className={`muted small ${total < 4 || total > meta.arrangement.max_total_bars ? "bad" : ""}`}>
            {total} bars · {Math.round((total * BEATS * 60) / bpm)} s at {bpm} BPM
            {total > 0 && (total < 4 || total > meta.arrangement.max_total_bars) ? ` (must be 4 to ${meta.arrangement.max_total_bars})` : ""}
          </span>
        </div>
        <p className="muted small">
          The AI is told where each section starts. It can land a few beats off, so events below are
          placed by the bar line, not by what the AI did.
        </p>
      </section>

      <section className="panel">
        <Head
          title="Events"
          info={[HELP.events, ...info.events.map((e) => `${e.label}. ${e.help}`)].join("\n")}
        />
        {total === 0 ? (
          <p className="muted">Add a section first.</p>
        ) : (
          <div className="gridwrap">
            <div className="grid" style={{ width: total * BAR_W + 86 }}>
              <div className="g-row g-sections">
                <span className="g-label" />
                {(() => {
                  let b = 1;
                  return arrangement.sections.map((s) => {
                    const start = b;
                    b += s.bars;
                    return (
                      <span
                        key={s.id}
                        className={`g-sec k-${s.kind}`}
                        style={{ width: s.bars * BAR_W }}
                        title={`${s.kind}, bars ${start}–${start + s.bars - 1}`}
                      >
                        {info.section_kinds.find((k) => k.id === s.kind)?.label} · {start}
                      </span>
                    );
                  });
                })()}
              </div>
              <div className="g-row g-ruler">
                <span className="g-label" />
                {Array.from({ length: total }, (_, i) => (
                  <span key={i} className="g-bar" style={{ width: BAR_W }}>
                    {(i + 1) % 4 === 1 || total <= 16 ? i + 1 : ""}
                  </span>
                ))}
              </div>
              {info.lanes.map((lane) => (
                <div className="g-row g-lane" key={lane.id} data-lane={lane.id}>
                  <span className="g-label">{lane.label}</span>
                  <div className="g-cells" style={{ width: total * BAR_W }}>
                    {Array.from({ length: total }, (_, i) => (
                      <button
                        type="button"
                        key={i}
                        className={`g-cell ${(i + 1) % 4 === 1 ? "phrase" : ""} ${pickBar === i + 1 ? "on" : ""}`}
                        style={{ width: BAR_W }}
                        aria-label={`${lane.label}, bar ${i + 1}`}
                        onClick={() => {
                          setSelected(null);
                          setPickBar(i + 1);
                        }}
                      />
                    ))}
                    {arrangement.events
                      .filter((e) => lanesOf(e, meta).includes(lane.id))
                      .map((e) => {
                        const [s, t] = span(e);
                        const left = (Math.max(s, 0) / BEATS) * BAR_W;
                        const width = Math.max(((Math.min(t, total * BEATS) - Math.max(s, 0)) / BEATS) * BAR_W, 6);
                        return (
                          <button
                            type="button"
                            key={e.id}
                            className={`g-event t-${e.type} ${selected === e.id ? "on" : ""}`}
                            style={{ left, width }}
                            title={`${summary(e, meta)} · bar ${e.bar}${e.beat > 1 ? `.${e.beat}` : ""}`}
                            aria-label={`${summary(e, meta)} at bar ${e.bar}`}
                            onClick={() => {
                              setPickBar(null);
                              setSelected(e.id);
                            }}
                          >
                            <span>{summary(e, meta)}</span>
                          </button>
                        );
                      })}
                    {playheadBar !== null && playheadBar >= 1 && playheadBar <= total + 1 && (
                      <span className="playhead" style={{ left: (playheadBar - 1) * BAR_W }} />
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {pickBar !== null && (
          <div className="evpanel" role="group" aria-label={`Add an event at bar ${pickBar}`}>
            <p>
              <strong>Bar {pickBar}</strong>
              <span className="muted small"> {secs(pickBar)?.kind ?? ""}. Add an event here:</span>
            </p>
            <div className="chips">
              {info.events.map((ev) => (
                <button
                  key={ev.id}
                  type="button"
                  disabled={!ev.supported}
                  title={ev.supported ? ev.help : `${ev.help} Arrives in ${ev.release}.`}
                  onClick={() => addEvent(ev.id, pickBar)}
                >
                  {ev.label}
                  {!ev.supported ? ` (${ev.release})` : ""}
                </button>
              ))}
            </div>
            <button type="button" className="link" onClick={() => setPickBar(null)}>
              Cancel
            </button>
          </div>
        )}

        {sel && (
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
            <button type="button" className="link" onClick={() => setSelected(null)}>
              Done
            </button>
          </div>
        )}
        {arrangement.events.length === 0 && pickBar === null && !sel && total > 0 && (
          <p className="muted small">Tap a bar in a lane to add a stop, a filter, a riser or a tag.</p>
        )}
      </section>
    </div>
  );
}
