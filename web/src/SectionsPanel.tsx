import { useEffect, useState } from "react";
import { Head } from "./controls";
import { HELP } from "./help";
import type { Meta, Section, TakeSection } from "./types";

type Row = TakeSection & { from: number }; // from: the row's place in the saved map

type Props = {
  meta: Meta;
  sections: Section[];
  busy: boolean;
  /** Fix where the sections are, or rename them. The audio stays as it is. */
  onSave: (sections: TakeSection[]) => Promise<void>;
  /** Play the sections in a new order: a new version of the song, joined so it flows. */
  onRearrange: (order: number[], smooth: boolean) => Promise<void>;
};

const fresh = (sections: Section[]): Row[] =>
  sections.map((s, i) => ({ id: s.id, kind: s.kind, bars: s.bars, name: s.name ?? "", from: i }));

/** The song's sections: what each is called, where it starts, and their order.
 *  Two kinds of change, one at a time: moving the lines between sections (the audio stays, only
 *  the map changes), or moving whole sections around (the audio is rebuilt in the new order). */
export default function SectionsPanel({ meta, sections, busy, onSave, onRearrange }: Props) {
  const [rows, setRows] = useState<Row[]>(() => fresh(sections));
  const [mode, setMode] = useState<"none" | "lines" | "order">("none");
  const [smooth, setSmooth] = useState(true);
  const key = JSON.stringify(sections.map((s) => [s.id, s.kind, s.bars, s.name]));
  useEffect(() => {
    setRows(fresh(sections));
    setMode("none");
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  const kinds = meta.arrangement.section_kinds;
  const label = (r: Row) => r.name || kinds.find((k) => k.id === r.kind)?.label || r.kind;
  const named = rows.some((r) => {
    const s = sections[r.from];
    return !s || s.kind !== r.kind || (s.name ?? "") !== r.name;
  });
  const dirty = mode !== "none" || named;

  const set = (i: number, patch: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  // a section grows into its neighbour, so the song keeps its length: the line between them moves
  const resize = (i: number, bars: number) => {
    const j = i + 1 < rows.length ? i + 1 : i - 1;
    if (j < 0) return;
    const delta = Math.round(bars) - rows[i].bars;
    if (rows[i].bars + delta < 1 || rows[j].bars - delta < 1) return;
    setRows(rows.map((r, k) => (k === i ? { ...r, bars: r.bars + delta } : k === j ? { ...r, bars: r.bars - delta } : r)));
    setMode("lines");
  };
  const split = (i: number) => {
    const r = rows[i];
    const a = Math.ceil(r.bars / 2);
    setRows([...rows.slice(0, i), { ...r, bars: a }, { ...r, id: "", bars: r.bars - a, name: "" }, ...rows.slice(i + 1)]);
    setMode("lines");
  };
  const merge = (i: number) => {
    const [a, b] = [rows[i], rows[i + 1]];
    setRows([...rows.slice(0, i), { ...a, bars: a.bars + b.bars }, ...rows.slice(i + 2)]);
    setMode("lines");
  };
  const move = (i: number, by: number) => {
    const j = i + by;
    if (j < 0 || j >= rows.length) return;
    const next = [...rows];
    [next[i], next[j]] = [next[j], next[i]];
    setRows(next);
    setMode(next.every((r, k) => r.from === k) ? "none" : "order");
  };

  const save = async () => {
    if (mode === "order") {
      // names and kinds first, on the map as it is now; then the new order
      if (named) await onSave([...rows].sort((a, b) => a.from - b.from).map(({ from: _f, ...r }) => r));
      await onRearrange(
        rows.map((r) => r.from),
        smooth,
      );
    } else {
      await onSave(rows.map(({ from: _f, ...r }) => r));
    }
  };

  let bar = 1;
  return (
    <section className="panel" aria-label="Sections">
      <Head title="Sections" info={HELP.songSections} />
      <p className="muted small">
        Fix where each section starts if the song does not match, rename them, or move them around. Change the lengths or
        the order, one at a time.
      </p>
      <ol className="sec-list">
        {rows.map((r, i) => {
          const first = bar;
          bar += r.bars;
          return (
            <li key={`${r.from}-${i}`} className="sec-row">
              <span className="muted small sec-at">
                {r.bars === 1 ? `bar ${first}` : `bars ${first}–${first + r.bars - 1}`}
              </span>
              <select aria-label={`Kind of section ${i + 1}`} value={r.kind} onChange={(e) => set(i, { kind: e.target.value })}>
                {kinds.map((k) => (
                  <option key={k.id} value={k.id}>
                    {k.label}
                  </option>
                ))}
              </select>
              <input
                type="text"
                aria-label={`Name of section ${i + 1}`}
                placeholder={label({ ...r, name: "" })}
                maxLength={40}
                value={r.name}
                onChange={(e) => set(i, { name: e.target.value })}
              />
              <input
                type="number"
                className="sec-bars"
                aria-label={`Bars in section ${i + 1}`}
                min={1}
                max={64}
                value={r.bars}
                disabled={mode === "order" || rows.length < 2}
                title={mode === "order" ? "Save or reset the new order first" : "The next section gives or takes the bars"}
                onChange={(e) => resize(i, Number(e.target.value) || r.bars)}
              />
              <span className="sec-tools">
                <button type="button" aria-label={`Split section ${i + 1}`} title="Split in two" disabled={mode === "order" || r.bars < 2} onClick={() => split(i)}>
                  ✂
                </button>
                <button
                  type="button"
                  aria-label={`Join section ${i + 1} with the next`}
                  title="Join with the next section"
                  disabled={mode === "order" || i + 1 >= rows.length}
                  onClick={() => merge(i)}
                >
                  ⊕
                </button>
                <button type="button" aria-label={`Move section ${i + 1} up`} title="Move earlier" disabled={mode === "lines" || i === 0} onClick={() => move(i, -1)}>
                  ↑
                </button>
                <button
                  type="button"
                  aria-label={`Move section ${i + 1} down`}
                  title="Move later"
                  disabled={mode === "lines" || i + 1 >= rows.length}
                  onClick={() => move(i, 1)}
                >
                  ↓
                </button>
              </span>
            </li>
          );
        })}
      </ol>
      {mode === "order" && (
        <>
          <p className="small">
            The song is rebuilt in this order from its own audio, cut on the bar lines. Lyrics move with their sections.
          </p>
          <label className="small">
            <input type="checkbox" checked={smooth} onChange={(e) => setSmooth(e.target.checked)} /> Smooth the joins (recommended): the
            engine redoes the bar before and after each new join so the song flows across it
          </label>
        </>
      )}
      {mode === "lines" && <p className="small">Only the map changes: the audio stays exactly as it is.</p>}
      <div className="actions">
        <button type="button" className="primary" disabled={!dirty || busy} onClick={() => void save()}>
          {mode === "order" ? "Rearrange the song" : "Save sections"}
        </button>
        <button type="button" disabled={!dirty} onClick={() => { setRows(fresh(sections)); setMode("none"); }}>
          Reset
        </button>
      </div>
    </section>
  );
}
