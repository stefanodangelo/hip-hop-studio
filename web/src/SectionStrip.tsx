import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
} from "react";
import { createPortal } from "react-dom";
import type { Meta, Section, TakeSection } from "./types";

type Row = TakeSection & { from: number }; // from: the row's place in the saved map

type Props = {
  meta: Meta;
  sections: Section[];
  barW: number;
  busy: boolean;
  /** Off for an imported song: its audio is a finished record, so a plain crossfade is the default. */
  smoothByDefault: boolean;
  /** Where the box for a new order goes: under the grid, not inside its row. */
  orderSlot: HTMLElement | null;
  /** A tap on a section selects its bars. */
  onPick: (firstBar: number) => void;
  /** A line between two sections moved: only the map changes, the audio stays as it is. */
  onSaveMap: (sections: TakeSection[]) => Promise<void>;
  /** Sections dragged into a new order: the song is rebuilt from its own audio. */
  onRearrange: (order: number[], smooth: boolean) => Promise<void>;
  /** "+" between sections: add one after section `after` (-1 is before the first). */
  onAdd: (after: number) => void;
  /** "−" on a section: the caller asks before taking it out. */
  onRemove: (i: number) => void;
};

const fresh = (sections: Section[]): Row[] =>
  sections.map((s, i) => ({
    id: s.id,
    kind: s.kind,
    bars: s.bars,
    name: s.name ?? "",
    from: i,
  }));
const strip = (rows: Row[]): TakeSection[] =>
  rows.map(({ from: _f, ...r }) => r);
const DRAG_PX = 4; // a press that moves less than this is a tap

/** The song's sections as one strip over the bar grid. Drag the line between two sections to move
 *  it (one grows, the other shrinks, the audio stays). Drag a section by its body to put it somewhere
 *  else, which rebuilds the song in the new order. Hover a line for "+", a section for "−". */
export default function SectionStrip({
  meta,
  sections,
  barW,
  busy,
  smoothByDefault,
  orderSlot,
  onPick,
  onSaveMap,
  onRearrange,
  onAdd,
  onRemove,
}: Props) {
  const [rows, setRows] = useState<Row[]>(() => fresh(sections));
  const [smooth, setSmooth] = useState(smoothByDefault);
  useEffect(() => setSmooth(smoothByDefault), [smoothByDefault]);
  const [dragging, setDragging] = useState<{
    type: "line" | "move";
    i: number;
  } | null>(null);
  const stripRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{
    type: "line" | "move";
    i: number;
    x0: number;
    rows: Row[];
    cur: Row[];
    moved: boolean;
  } | null>(null);
  const swallowClick = useRef(false);

  const key = JSON.stringify(
    sections.map((s) => [s.id, s.kind, s.bars, s.name]),
  );
  useEffect(() => setRows(fresh(sections)), [key]); // eslint-disable-line react-hooks/exhaustive-deps

  const reordered = rows.some((r, k) => r.from !== k);
  const locked = busy || reordered; // a new order waits to be applied or reset first
  const total = rows.reduce((n, r) => n + r.bars, 0);
  const label = (r: { kind: string; name?: string }) =>
    r.name ||
    meta.arrangement.section_kinds.find((k) => k.id === r.kind)?.label ||
    r.kind;

  // the line before row j moves by `by` bars: row j-1 grows, row j shrinks (or the other way)
  const shift = (base: Row[], j: number, by: number): Row[] => {
    const lo = 1 - base[j - 1].bars;
    const hi = base[j].bars - 1;
    const d = Math.max(lo, Math.min(hi, by));
    return base.map((r, k) =>
      k === j - 1
        ? { ...r, bars: r.bars + d }
        : k === j
          ? { ...r, bars: r.bars - d }
          : r,
    );
  };
  // where row i lands when the pointer is at x: past the middle of a neighbour, it swaps
  const place = (base: Row[], i: number, x: number): Row[] => {
    const others = base.filter((_r, k) => k !== i);
    let at = 0;
    let edge = 0;
    for (const r of others) {
      if (x < (edge + r.bars / 2) * barW) break;
      edge += r.bars;
      at++;
    }
    others.splice(at, 0, base[i]);
    return others;
  };

  const down = (
    e: PointerEvent<HTMLElement>,
    type: "line" | "move",
    i: number,
  ) => {
    if (e.button !== 0 || (type === "line" ? locked : busy)) return;
    dragRef.current = { type, i, x0: e.clientX, rows, cur: rows, moved: false };
  };
  const move = (e: PointerEvent<HTMLElement>) => {
    const d = dragRef.current;
    if (!d) return;
    const dx = e.clientX - d.x0;
    if (!d.moved) {
      if (Math.abs(dx) < DRAG_PX) return;
      d.moved = true;
      e.currentTarget.setPointerCapture(e.pointerId);
      setDragging({ type: d.type, i: d.i });
    }
    if (d.type === "line") d.cur = shift(d.rows, d.i, Math.round(dx / barW));
    else {
      const left = stripRef.current?.getBoundingClientRect().left ?? 0;
      d.cur = place(d.rows, d.i, e.clientX - left);
      setDragging({ type: "move", i: d.cur.indexOf(d.rows[d.i]) });
    }
    setRows(d.cur);
  };
  const up = () => {
    const d = dragRef.current;
    dragRef.current = null;
    if (!d?.moved) return;
    swallowClick.current = true; // the click that ends a drag is not a tap
    setTimeout(() => (swallowClick.current = false), 0);
    setDragging(null);
    if (d.type === "line" && d.cur.some((r, k) => r.bars !== d.rows[k].bars))
      save(d.cur);
  };
  const cancel = () => {
    const d = dragRef.current;
    dragRef.current = null;
    setDragging(null);
    if (d?.moved) setRows(d.rows);
  };
  // only the map changes; if it cannot be saved, the strip goes back to the song as it is
  const save = (next: Row[]) =>
    void onSaveMap(strip(next)).catch(() => setRows(fresh(sections)));
  const tapped = () => {
    if (!swallowClick.current) return true;
    swallowClick.current = false;
    return false;
  };

  // the keyboard does the same: arrows on a line move it a bar, Alt+arrows on a section move it
  const lineKey = (e: KeyboardEvent, j: number) => {
    const by = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
    if (!by || locked || j <= 0 || j >= rows.length) return;
    e.preventDefault();
    e.stopPropagation();
    const next = shift(rows, j, by);
    if (next[j].bars === rows[j].bars) return;
    setRows(next);
    save(next);
  };
  const secKey = (e: KeyboardEvent, i: number) => {
    const by = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
    if (!by || !e.altKey || busy) return;
    const j = i + by;
    if (j < 0 || j >= rows.length) return;
    e.preventDefault();
    const next = [...rows];
    [next[i], next[j]] = [next[j], next[i]];
    setRows(next);
  };

  let bar = 1;
  const lines: { j: number; at: number }[] = [];
  const blocks = rows.map((r, i) => {
    const first = bar;
    bar += r.bars;
    lines.push({ j: i, at: first - 1 });
    const moving = dragging?.type === "move" && dragging.i === i;
    return (
      <div
        key={`${r.from}-${r.id}`}
        className={`s-block k-${r.kind} ${moving ? "moving" : ""}`}
        style={{ width: r.bars * barW }}
      >
        <button
          type="button"
          className="s-body"
          aria-label={`Select ${r.kind}, bars ${first} to ${first + r.bars - 1}`}
          title="Tap to select, drag to move. Alt+arrows move it too."
          onPointerDown={(e) => down(e, "move", i)}
          onPointerMove={move}
          onPointerUp={up}
          onPointerCancel={cancel}
          onKeyDown={(e) => secKey(e, i)}
          onClick={() =>
            tapped() &&
            onPick(sections.slice(0, r.from).reduce((n, s) => n + s.bars, 1))
          }
        >
          {label(r)} · {first}
        </button>
        <button
          type="button"
          className="s-del"
          aria-label={`Remove ${label(r)} at bar ${first}`}
          title="Remove this section"
          disabled={locked || rows.length < 2}
          onClick={() => onRemove(r.from)}
        >
          −
        </button>
      </div>
    );
  });
  lines.push({ j: rows.length, at: total });

  return (
    <>
      <div
        className={`s-strip ${dragging ? `dragging-${dragging.type}` : ""}`}
        ref={stripRef}
        style={{ width: total * barW }}
      >
        {blocks}
        {lines.map(({ j, at }) => {
          const inner = j > 0 && j < rows.length;
          const after = j - 1;
          const where =
            j === 0
              ? "at the start"
              : `after ${label(rows[after])} at bar ${at - rows[after].bars + 1}`;
          return (
            <div
              key={`line-${j}`}
              className={`s-line ${inner ? "inner" : "outer"} ${dragging?.type === "line" && dragging.i === j ? "on" : ""}`}
              style={{ left: at * barW }}
              role={inner ? "separator" : undefined}
              aria-orientation={inner ? "vertical" : undefined}
              aria-label={
                inner
                  ? `Line between ${label(rows[after])} and ${label(rows[j])}, bar ${at + 1}`
                  : undefined
              }
              aria-valuenow={inner ? at + 1 : undefined}
              tabIndex={inner && !locked ? 0 : undefined}
              onPointerDown={inner ? (e) => down(e, "line", j) : undefined}
              onPointerMove={inner ? move : undefined}
              onPointerUp={inner ? up : undefined}
              onPointerCancel={inner ? cancel : undefined}
              onKeyDown={(e) => lineKey(e, j)}
            >
              <button
                type="button"
                className="s-add"
                aria-label={`Add a section ${where}`}
                title="Add a section here"
                disabled={locked}
                onClick={() => tapped() && onAdd(after)}
              >
                +
              </button>
            </div>
          );
        })}
      </div>
      {reordered &&
        orderSlot &&
        createPortal(
          <div className="s-order" role="group" aria-label="New order">
            <p className="small">
              New order: {rows.map((r) => label(r)).join(" → ")}. The song is
              rebuilt in this order from its own audio, cut on the bar lines.
              Lyrics move with their sections.
            </p>
            <label className="small">
              <input
                type="checkbox"
                checked={smooth}
                onChange={(e) => setSmooth(e.target.checked)}
              />{" "}
              Smooth the joins{smoothByDefault ? " (recommended)" : ""}: the engine redoes the bar before
              and after each new join so the song flows across it
            </label>
            <div className="actions">
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() =>
                  void onRearrange(
                    rows.map((r) => r.from),
                    smooth,
                  ).then(() => setRows(fresh(sections)))
                }
              >
                Rearrange the song
              </button>
              <button type="button" onClick={() => setRows(fresh(sections))}>
                Reset
              </button>
            </div>
          </div>,
          orderSlot,
        )}
    </>
  );
}
