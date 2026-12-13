import { useState } from "react";
import { Field, Info, Seg } from "./controls";
import { HELP } from "./help";
import type { AnyLane, Arrangement as Arr, Brief, Meta, Section, SectionVocals, Take } from "./types";

type Layer = "lead" | "adlibs" | "vocalisms";
const LEVEL_LANES: { id: AnyLane; label: string }[] = [
  { id: "drums", label: "Drums + 808" },
  { id: "music", label: "Music" },
  { id: "lead", label: "Lead vocal" },
  { id: "adlibs", label: "Ad-libs" },
  { id: "vocalisms", label: "Vocalisms" },
];

/** Earlier sections of the same length, for a "same as" choice. */
function earlier(sections: Section[], i: number): Section[] {
  return sections.slice(0, i).filter((s) => s.bars === sections[i].bars);
}

type Common = { arrangement: Arr; brief: Brief; meta: Meta; onChange: (a: Arr) => void };

/** What each voice layer does in one section of the plan. */
export function SectionVocalsEditor({ arrangement, brief, meta, onChange, index: i }: Common & { index: number }) {
  const v = meta.vocals;
  const layers = brief.vocals.layers as Layer[];
  const s = arrangement.sections[i];
  if (!s) return null;
  if (layers.length === 0) return <p className="muted small">Turn on Lead, Ad-libs or Vocalisms in the Brief to plan vocals for each section.</p>;
  const setVocals = (layer: Layer, patch: Record<string, unknown>) => {
    const sections = arrangement.sections.map((x, j) => {
      if (j !== i) return x;
      const next = { ...x.vocals, [layer]: { ...x.vocals[layer], ...patch } } as SectionVocals;
      return { ...x, vocals: next };
    });
    onChange({ ...arrangement, sections });
  };
  const kindLabel = (id: string) => meta.arrangement.section_kinds.find((k) => k.id === id)?.label ?? id;
  const same = earlier(arrangement.sections, i);
  return (
    <div className="vsec-edit">
      {!v.available && <p className="check drift">{v.why}</p>}
              {layers.includes("lead") && (
                <div className="vlayer">
                  <div className="head">
                    <label className="check-row">
                      <input type="checkbox" aria-label={`Lead on, section ${i + 1}`} checked={s.vocals.lead.on} onChange={(e) => setVocals("lead", { on: e.target.checked })} />{" "}
                      Lead
                    </label>
                    <Info about="the lead layer" text={HELP.lead} />
                  </div>
                  {s.vocals.lead.on && (
                    <>
                      <textarea
                        rows={3}
                        aria-label={`Lead lyrics, section ${i + 1}`}
                        maxLength={2000}
                        placeholder="Lyrics, one line per bar or two"
                        value={s.vocals.lead.lyrics}
                        onChange={(e) => setVocals("lead", { lyrics: e.target.value })}
                      />
                      <Seg value={s.vocals.lead.delivery} options={v.lead_delivery} onChange={(delivery) => setVocals("lead", { delivery })} />
                      {same.length > 0 && (
                        <select aria-label={`Lead same as, section ${i + 1}`} value={s.vocals.lead.same_as ?? ""} onChange={(e) => setVocals("lead", { same_as: e.target.value || null })}>
                          <option value="">Make new audio</option>
                          {same.map((o) => (
                            <option key={o.id} value={o.id}>
                              Same as {kindLabel(o.kind)} {o.bars} bars
                            </option>
                          ))}
                        </select>
                      )}
                    </>
                  )}
                </div>
              )}
              {layers.includes("adlibs") && (
                <div className="vlayer">
                  <div className="head">
                    <label className="check-row">
                      <input type="checkbox" aria-label={`Ad-libs on, section ${i + 1}`} checked={s.vocals.adlibs.on} onChange={(e) => setVocals("adlibs", { on: e.target.checked })} />{" "}
                      Ad-libs
                    </label>
                    <Info about="the ad-libs layer" text={HELP.adlibs} />
                  </div>
                  {s.vocals.adlibs.on && (
                    <>
                      <input
                        type="text"
                        aria-label={`Ad-lib words, section ${i + 1}`}
                        maxLength={200}
                        placeholder="Words, e.g. yeah, uh, skrrt"
                        value={s.vocals.adlibs.cue}
                        onChange={(e) => setVocals("adlibs", { cue: e.target.value })}
                      />
                      <Seg value={s.vocals.adlibs.density} options={v.adlib_density} onChange={(density) => setVocals("adlibs", { density })} />
                      <Seg value={s.vocals.adlibs.delivery} options={v.adlib_delivery} onChange={(delivery) => setVocals("adlibs", { delivery })} />
                      {same.length > 0 && (
                        <select aria-label={`Ad-libs same as, section ${i + 1}`} value={s.vocals.adlibs.same_as ?? ""} onChange={(e) => setVocals("adlibs", { same_as: e.target.value || null })}>
                          <option value="">Make new audio</option>
                          {same.map((o) => (
                            <option key={o.id} value={o.id}>
                              Same as {kindLabel(o.kind)} {o.bars} bars
                            </option>
                          ))}
                        </select>
                      )}
                    </>
                  )}
                </div>
              )}
              {layers.includes("vocalisms") && (
                <div className="vlayer">
                  <div className="head">
                    <label className="check-row">
                      <input type="checkbox" aria-label={`Vocalisms on, section ${i + 1}`} checked={s.vocals.vocalisms.on} onChange={(e) => setVocals("vocalisms", { on: e.target.checked })} />{" "}
                      Vocalisms
                    </label>
                    <Info about="the vocalisms layer" text={HELP.vocalisms} />
                  </div>
                  {s.vocals.vocalisms.on && (
                    <>
                      <Seg value={s.vocals.vocalisms.kind} options={v.vocalism_kind} onChange={(kind) => setVocals("vocalisms", { kind })} />
                      <Seg value={s.vocals.vocalisms.delivery} options={v.vocalism_delivery} onChange={(delivery) => setVocals("vocalisms", { delivery })} />
                    </>
                  )}
                </div>
              )}
    </div>
  );
}

/** How loud each lane is in the mix. */
export function Levels({ arrangement, brief, meta, takes, onChange }: Common & { takes: Take[] }) {
  const layers = brief.vocals.layers as Layer[];
  const lanesSeen = new Set(takes.flatMap((t) => Object.keys(t.lanes ?? {})));
  const extra = [...lanesSeen]
    .filter((k) => k === "sample" || k.startsWith("inst_"))
    .sort()
    .map((k) => ({
      id: k as AnyLane,
      label: k === "sample" ? "Sample" : (meta.instruments.find((i) => `inst_${i.id}` === k)?.label ?? k),
    }));
  const setLevel = (lane: AnyLane, db: number) => {
    const levels = { ...arrangement.levels };
    if (db === 0) delete levels[lane];
    else levels[lane] = db;
    onChange({ ...arrangement, levels });
  };
  return (
    <div className="levels">
      {[...LEVEL_LANES.filter((l) => l.id === "drums" || l.id === "music" || layers.includes(l.id as Layer)), ...extra].map((l) => {
        const db = arrangement.levels[l.id] ?? 0;
        return (
          <label key={l.id} className="level">
            <span>
              {l.label} <span className="hint">{db > 0 ? "+" : ""}{db} dB</span>
            </span>
            <input type="range" aria-label={`${l.label} level`} min={-24} max={12} value={db} onChange={(e) => setLevel(l.id, Number(e.target.value))} />
          </label>
        );
      })}
    </div>
  );
}

/** Sing the planned vocals over a finished song take. */
export function MakeVocals({ arrangement, brief, meta, takes, busy, onMake }: Omit<Common, "onChange"> & { takes: Take[]; busy: boolean; onMake: (takeId: string, count: number) => void }) {
  const v = meta.vocals;
  const layers = brief.vocals.layers as Layer[];
  const finished = takes.filter((t) => t.kind === "song" && t.status === "ok" && t.lanes);
  const [takeId, setTakeId] = useState<string | null>(null);
  const [count, setCount] = useState(1);
  const chosen = finished.find((t) => t.id === takeId) ?? [...finished].reverse().find((t) => !t.parent) ?? finished[finished.length - 1];
  const anyOn = arrangement.sections.some((s) => layers.some((l) => s.vocals[l].on));
  if (layers.length === 0) return <p className="muted small">The Brief has no vocal layers on.</p>;
  if (finished.length === 0) return <p className="muted small">Make a song take first, then add vocals to it here.</p>;
  return (
    <>
      <Field label="Over this take" info={HELP.overTake}>
        <select aria-label="Take to add vocals to" value={chosen?.id ?? ""} onChange={(e) => setTakeId(e.target.value)}>
          {finished.map((t) => (
            <option key={t.id} value={t.id}>
              Take {t.number}
              {t.edit ? ` · ${t.edit.label}` : ""}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Versions to make" info={HELP.versions}>
        <Seg value={count} options={[1, 2, 3].map((n) => ({ id: n, label: String(n) }))} onChange={setCount} />
      </Field>
      <button type="button" className="primary big" disabled={busy || !v.available || !anyOn || !chosen} onClick={() => chosen && onMake(chosen.id, count)}>
        {busy ? "Making…" : `Make vocals (${count} version${count > 1 ? "s" : ""})`}
      </button>
      {!anyOn && <p className="muted small">Switch on at least one layer in a section.</p>}
      <p className="muted small">Each version is a new take, so the beat take you started from stays as it is. Redo single parts later in Edit.</p>
    </>
  );
}
