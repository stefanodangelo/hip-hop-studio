import { useState, type ReactNode } from "react";
import { AddEvent, BEATS, emptyVocals, EventEditor, lanesOf, newId, span, summary } from "./Arrangement";
import { Field, Head } from "./controls";
import { Icon, laneColor, useBarWidth, useHeadWidth } from "./daw";
import { HELP } from "./help";
import { Levels, MakeVocals, SectionVocalsEditor } from "./Vocals";
import type { Arrangement as Arr, Asset, Brief, Meta, Section, Take } from "./types";

type Tab = "section" | "event" | "mix";
type Layer = "lead" | "adlibs" | "vocalisms";

type Props = {
  arrangement: Arr;
  brief: Brief;
  meta: Meta;
  assets: Asset[];
  takes: Take[];
  busy: boolean;
  playheadBar: number | null;
  /** The toolbar's buttons on the left: Make song and its note. */
  makeButton: ReactNode;
  /** The song takes, shown under the timeline. */
  songTakes: ReactNode;
  next: ReactNode;
  onChange: (a: Arr) => void;
  onUpload: (f: File) => Promise<void>;
  onMakeVocals: (takeId: string, count: number) => void;
};

/** Arrange on the timeline: the sections, the events lanes and the vocal plan are rows of one grid,
 *  and the inspector edits whatever is picked. */
export default function ArrangeView(p: Props) {
  const { arrangement, meta, brief } = p;
  const info = meta.arrangement;
  const total = arrangement.sections.reduce((n, s) => n + s.bars, 0);
  const HEAD = useHeadWidth();
  const fit = useBarWidth(total, HEAD);
  const barW = fit.barW;
  const [secIdx, setSecIdx] = useState(0);
  const [tab, setTab] = useState<Tab>("section");
  const [pickBar, setPickBar] = useState<number | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const sel = arrangement.events.find((e) => e.id === selected) ?? null;
  const i = Math.min(secIdx, Math.max(0, arrangement.sections.length - 1));
  const s = arrangement.sections[i];
  const firsts = arrangement.sections.reduce<number[]>((a, _x, k) => [...a, k === 0 ? 1 : a[k - 1] + arrangement.sections[k - 1].bars], []);
  const kindLabel = (id: string) => info.section_kinds.find((k) => k.id === id)?.label ?? id;
  const label = (x: Section) => x.name || kindLabel(x.kind);
  const layers = brief.vocals.layers as Layer[];

  const setSections = (sections: Section[]) => p.onChange({ ...arrangement, sections });
  const setSection = (k: number, patch: Partial<Section>) => setSections(arrangement.sections.map((x, j) => (j === k ? { ...x, ...patch } : x)));
  const move = (k: number, d: -1 | 1) => {
    const next = [...arrangement.sections];
    const j = k + d;
    if (j < 0 || j >= next.length) return;
    [next[k], next[j]] = [next[j], next[k]];
    setSections(next);
    setSecIdx(j);
  };
  const insertAfter = (k: number) => {
    const like = arrangement.sections[Math.max(0, k)];
    const next = [...arrangement.sections];
    next.splice(k + 1, 0, { id: newId(), kind: like?.kind === "hook" ? "verse" : like?.kind ?? "verse", bars: like?.bars ?? 8, name: "", vocals: emptyVocals() });
    setSections(next);
    setSecIdx(k + 1);
    setTab("section");
  };
  const applyTemplate = (id: string) => {
    const t = info.templates.find((x) => x.id === id);
    if (!t) return;
    if (arrangement.events.length > 0 && !window.confirm("Changing the layout keeps your events where they are. Continue?")) return;
    p.onChange({ ...arrangement, sections: t.arrangement.sections.map((x) => ({ ...x, id: newId() })) });
    setSecIdx(0);
  };
  const pickSection = (k: number) => {
    setSecIdx(k);
    setTab("section");
  };
  const W = total * barW;
  const every = barW >= 40 ? 1 : barW >= 22 ? 2 : 4;
  const tooShort = total < 4 || total > info.max_total_bars;

  const timeline = (
    <div className="tl-scroll">
      <div className="tl" style={{ width: HEAD + W, ["--bw" as string]: `${barW}px`, ["--head" as string]: `${HEAD}px` }}>
        <div className="tl-row r-ruler">
          <div className="tl-head tl-rhead">Bar</div>
          <div className="tl-ruler static" style={{ width: W }}>
            {Array.from({ length: total }, (_, k) => (
              <span key={k} className={`tick ${k % 4 === 0 ? "phrase" : ""}`} style={{ left: k * barW, width: barW }}>
                {k % every === 0 ? k + 1 : ""}
              </span>
            ))}
          </div>
        </div>
        <div className="tl-row r-sections tall">
          <div className="tl-head tl-rhead">Sections</div>
          <div className="tl-sections plan-secs" style={{ width: W }}>
            {arrangement.sections.map((x, k) => (
              <button
                key={x.id}
                type="button"
                className={`sec k-${x.kind} ${k === i && tab === "section" ? "on" : ""}`}
                style={{ left: (firsts[k] - 1) * barW, width: x.bars * barW }}
                aria-label={`Section ${k + 1}: ${label(x)}, bars ${firsts[k]} to ${firsts[k] + x.bars - 1}`}
                aria-pressed={k === i && tab === "section"}
                onClick={() => pickSection(k)}
              >
                <span>{label(x)}</span>
                <span className="mono">{x.bars}</span>
              </button>
            ))}
            {arrangement.sections.map((x, k) => (
              <button
                key={`add-${x.id}`}
                type="button"
                className="sec-add"
                style={{ left: (firsts[k] + x.bars - 1) * barW }}
                aria-label={`Add a section after ${label(x)} at bar ${firsts[k]}`}
                title="Add a section here"
                onClick={() => insertAfter(k)}
              >
                <Icon name="plus" size={11} />
              </button>
            ))}
          </div>
        </div>
        {info.lanes.map((lane) => (
          <div className="tl-row" key={lane.id} data-lane={lane.id}>
            <div className="tl-head">
              <span className="tl-color" style={{ background: laneColor(lane.id) }} />
              <div className="tl-name">
                <span>{lane.label}</span>
                <span className="muted small">events</span>
              </div>
            </div>
            <div className="tl-lane ev-lane" style={{ width: W }}>
              {Array.from({ length: total }, (_, k) => (
                <button
                  type="button"
                  key={k}
                  className={`ev-cell ${k % 4 === 0 ? "phrase" : ""} ${pickBar === k + 1 ? "on" : ""}`}
                  style={{ left: k * barW, width: barW }}
                  aria-label={`${lane.label}, bar ${k + 1}`}
                  onClick={() => {
                    setSelected(null);
                    setPickBar(k + 1);
                    setTab("event");
                  }}
                />
              ))}
              {arrangement.events
                .filter((e) => lanesOf(e, meta).includes(lane.id))
                .map((e) => {
                  const [a, b] = span(e);
                  return (
                    <button
                      type="button"
                      key={e.id}
                      className={`ev t-${e.type} ${selected === e.id ? "on" : ""}`}
                      style={{ left: (Math.max(a, 0) / BEATS) * barW, width: Math.max(((Math.min(b, total * BEATS) - Math.max(a, 0)) / BEATS) * barW, 8) }}
                      title={`${summary(e, meta)} · bar ${e.bar}${e.beat > 1 ? `.${e.beat}` : ""}`}
                      aria-label={`${summary(e, meta)} at bar ${e.bar}`}
                      onClick={() => {
                        setPickBar(null);
                        setSelected(e.id);
                        setTab("event");
                      }}
                    >
                      {summary(e, meta)}
                    </button>
                  );
                })}
              {p.playheadBar !== null && p.playheadBar >= 1 && p.playheadBar <= total + 1 && (
                <span className="tl-head-line local" style={{ left: (p.playheadBar - 1) * barW }} />
              )}
            </div>
          </div>
        ))}
        {layers.length > 0 && (
          <>
            <div className="tl-row r-group">
              <div className="tl-head tl-group">
                <span>Vocal plan</span>
              </div>
              <div className="tl-groupline" style={{ width: W }} />
            </div>
            {layers.map((l) => (
              <div className="tl-row" key={l}>
                <div className="tl-head in-group">
                  <span className="tl-color" style={{ background: laneColor(l) }} />
                  <div className="tl-name">
                    <span>{meta.vocals.layers.find((x) => x.id === l)?.label ?? l}</span>
                  </div>
                </div>
                <div className="tl-lane plan-lane" style={{ width: W, ["--c" as string]: laneColor(l) }}>
                  {arrangement.sections.map((x, k) => {
                    const v = x.vocals[l];
                    const text = l === "lead" ? x.vocals.lead.lyrics.split("\n")[0] : l === "adlibs" ? x.vocals.adlibs.cue : x.vocals.vocalisms.kind;
                    return (
                      <button
                        key={x.id}
                        type="button"
                        className={`plan ${v.on ? "on" : ""}`}
                        style={{ left: (firsts[k] - 1) * barW, width: x.bars * barW }}
                        aria-label={`${meta.vocals.layers.find((y) => y.id === l)?.label ?? l} in ${label(x)}, bars ${firsts[k]} to ${firsts[k] + x.bars - 1}: ${v.on ? "on" : "off"}`}
                        onClick={() => pickSection(k)}
                      >
                        {v.on ? text || "on" : ""}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </>
        )}
      </div>
    </div>
  );

  const sectionTab = s ? (
    <div className="insp-body">
      <div className="insp-sel">
        <strong>
          {label(s)} · bars {firsts[i]}–{firsts[i] + s.bars - 1}
        </strong>
        <span className="muted small"> section {i + 1} of {arrangement.sections.length}</span>
      </div>
      <div className="row tight">
        <Field label="Kind" info={HELP.sections}>
          <select aria-label={`Section ${i + 1} type`} value={s.kind} onChange={(e) => setSection(i, { kind: e.target.value })}>
            {info.section_kinds.map((k) => (
              <option key={k.id} value={k.id}>
                {k.label}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Bars" info={HELP.sections}>
          <input
            type="number"
            aria-label={`Section ${i + 1} bars`}
            min={1}
            max={64}
            value={s.bars}
            onChange={(e) => setSection(i, { bars: Math.max(1, Math.min(64, Number(e.target.value) || 1)) })}
          />
        </Field>
      </div>
      <div className="actions">
        <button type="button" onClick={() => move(i, -1)} disabled={i === 0} aria-label="Move earlier">
          ← Earlier
        </button>
        <button type="button" onClick={() => move(i, 1)} disabled={i === arrangement.sections.length - 1} aria-label="Move later">
          Later →
        </button>
        <button type="button" onClick={() => insertAfter(i)}>
          + Section after
        </button>
        <button
          type="button"
          className="danger-link"
          disabled={arrangement.sections.length < 2}
          aria-label={`Delete section ${i + 1}`}
          onClick={() => {
            setSections(arrangement.sections.filter((_x, j) => j !== i));
            setSecIdx(Math.max(0, i - 1));
          }}
        >
          Delete
        </button>
      </div>
      <div className="insp-block">
        <Head title="Vocals in this section" info={HELP.vocalPlan} />
        <SectionVocalsEditor arrangement={arrangement} brief={brief} meta={meta} index={i} onChange={p.onChange} />
      </div>
    </div>
  ) : (
    <div className="insp-body">
      <p className="muted">Add a section first.</p>
    </div>
  );

  const eventTab = (
    <div className="insp-body">
      {sel ? (
        <EventEditor sel={sel} arrangement={arrangement} meta={meta} assets={p.assets} onChange={p.onChange} onDone={() => setSelected(null)} onUpload={p.onUpload} />
      ) : pickBar !== null ? (
        <AddEvent
          bar={pickBar}
          arrangement={arrangement}
          meta={meta}
          assets={p.assets}
          onChange={p.onChange}
          onAdded={(id) => {
            setSelected(id);
            setPickBar(null);
          }}
          onCancel={() => setPickBar(null)}
        />
      ) : (
        <p className="muted small">Click a bar in the Drums + 808 or Music row to add a stop, a filter, a riser or a tag. Click an event to change it.</p>
      )}
      <p className="muted small">{HELP.events.split("\n")[0]}</p>
    </div>
  );

  const mixTab = (
    <div className="insp-body">
      <div className="insp-block">
        <Head title="Levels" info={HELP.levels} />
        <Levels arrangement={arrangement} brief={brief} meta={meta} takes={p.takes} onChange={p.onChange} />
      </div>
      <div className="insp-block">
        <Head title="Make vocals" info={HELP.makeVocals} />
        <MakeVocals arrangement={arrangement} brief={brief} meta={meta} takes={p.takes} busy={p.busy} onMake={p.onMakeVocals} />
      </div>
    </div>
  );

  return (
    <div className="stage arrange">
      <div className="toolbar">
        {p.makeButton}
        <span className={`muted small ${tooShort ? "bad" : ""}`}>
          {total} bars · {Math.round((total * BEATS * 60) / brief.bpm)} s at {brief.bpm} BPM
          {total > 0 && tooShort ? ` (must be 4 to ${info.max_total_bars})` : ""}
        </span>
        <select aria-label="Start from a layout" value="" onChange={(e) => applyTemplate(e.target.value)}>
          <option value="">Start from a layout…</option>
          {info.templates.map((t) => (
            <option key={t.id} value={t.id}>
              {t.label}
            </option>
          ))}
        </select>
        <button type="button" onClick={() => insertAfter(arrangement.sections.length - 1)}>
          + Section
        </button>
        <div className="t-zoom">
          <button type="button" aria-label="Zoom out" onClick={fit.zoomOut}>
            <Icon name="zoomOut" />
          </button>
          <button type="button" aria-label="Zoom in" onClick={fit.zoomIn}>
            <Icon name="zoomIn" />
          </button>
          {!fit.fitted && (
            <button type="button" className="link small" onClick={fit.fit}>
              Fit
            </button>
          )}
        </div>
        <span className="spacer" />
        {p.next}
      </div>
      <div className="stage-body">
        <div className="tl-wrap" ref={fit.ref}>
          {timeline}
          <p className="muted small tl-note">
            The AI is told where each section starts. It can land a few beats off, so events are placed by the bar line, not by what the AI did.
          </p>
          <div className="dock" id="song-takes">{p.songTakes}</div>
        </div>
        <aside className="inspector" aria-label="Inspector">
          <div className="insp-tabs" role="tablist" aria-label="Inspector">
            {(
              [
                ["section", "Section"],
                ["event", "Events"],
                ["mix", "Levels & vocals"],
              ] as [Tab, string][]
            ).map(([id, text]) => (
              <button key={id} type="button" role="tab" aria-selected={tab === id} className={tab === id ? "on" : ""} onClick={() => setTab(id)}>
                {text}
              </button>
            ))}
          </div>
          {tab === "section" && sectionTab}
          {tab === "event" && eventTab}
          {tab === "mix" && mixTab}
        </aside>
      </div>
    </div>
  );
}
