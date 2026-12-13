import { useEffect, useMemo, useState } from "react";
import { api } from "./api";
import { Head } from "./controls";
import { HELP } from "./help";
import type { Meta, Section, Take, VocalLane } from "./types";

const VOCALS: VocalLane[] = ["lead", "adlibs", "vocalisms"];
// kinds a rapper usually has words in; the others start as "no lead here"
const WORDY = new Set(["verse", "hook", "bridge"]);

/** What each section's box starts with: the words this version was sung with, or else the plan's
 *  lead lyrics from Arrange (a "same as" section shows the words of the section it copies). */
export function prefillLyrics(base: Take, sections: Section[]): Record<string, string> {
  if (base.lyrics) return Object.fromEntries(sections.map((s) => [s.id, base.lyrics?.[s.id] ?? ""]));
  const byId = new Map(sections.map((s) => [s.id, s]));
  return Object.fromEntries(
    sections.map((s) => {
      const lead = s.vocals?.lead;
      if (!lead?.on) return [s.id, ""];
      const src = lead.same_as ? byId.get(lead.same_as)?.vocals?.lead : undefined;
      return [s.id, (src?.lyrics || lead.lyrics || "").trim()];
    }),
  );
}

/** The vocals on/off switch: it changes the mix of the same take in place. */
export function useVocalsSwitch(songId: string, base: Take, onSong: (takes: Take[]) => void, onError: (e: unknown) => void) {
  const have = VOCALS.filter((l) => base.lanes?.[l]);
  const on = have.length > 0 && !have.some((l) => (base.muted ?? []).includes(l));
  const [switching, setSwitching] = useState(false);
  const flip = async (next: boolean) => {
    setSwitching(true);
    try {
      const s = await api.setVocalsOn(songId, base.id, next);
      onSong(s.takes);
    } catch (e) {
      onError(e);
    } finally {
      setSwitching(false);
    }
  };
  return { have, on, switching, flip };
}

/** The switch itself, for the Vocals track and the Export step. */
export function VocalsSwitch({ songId, base, working, onSong, onError, compact = false }: { songId: string; base: Take; working: boolean; onSong: (takes: Take[]) => void; onError: (e: unknown) => void; compact?: boolean }) {
  const { have, on, switching, flip } = useVocalsSwitch(songId, base, onSong, onError);
  if (have.length === 0) return compact ? <span className="muted small">none yet</span> : null;
  return (
    <label className={`switch ${compact ? "compact" : ""}`} title={on ? "Switch the vocals off for the instrumental" : "Switch the vocals back on"}>
      <input type="checkbox" role="switch" aria-label="Vocals on" checked={on} disabled={switching || working} onChange={(e) => void flip(e.target.checked)} />
      <span className="track" aria-hidden />
      {on ? "On" : "Off"}
    </label>
  );
}

type Props = {
  songId: string;
  meta: Meta;
  base: Take;
  /** the take's own sections, in order: the lyrics follow them */
  sections: Section[];
  busy: boolean;
  /** an edit is being made on top of this version */
  working: boolean;
  onSong: (takes: Take[]) => void;
  onError: (e: unknown) => void;
};

export default function StudioVocals({ songId, meta, base, sections, busy, working, onSong, onError }: Props) {
  const { have, on } = useVocalsSwitch(songId, base, onSong, onError);
  const kindLabel = (k: string) => meta.arrangement.section_kinds.find((x) => x.id === k)?.label ?? k;
  const label = (s: Section) => s.name || kindLabel(s.kind);

  // the boxes start again from the song whenever the song or its sections change, not while typing
  const shape = `${base.id}|${sections.map((s) => `${s.id}:${s.bars}`).join(",")}`;
  const start = useMemo(() => prefillLyrics(base, sections), [shape]); // eslint-disable-line react-hooks/exhaustive-deps
  const [text, setText] = useState(start);
  useEffect(() => setText(start), [start]);
  const [note, setNote] = useState<string | null>(null);

  const firsts = sections.reduce<number[]>((a, _s, i) => [...a, i === 0 ? 1 : a[i - 1] + sections[i - 1].bars], []);
  const filled = sections.filter((s) => (text[s.id] ?? "").trim());
  const changed = sections.some((s) => (text[s.id] ?? "").trim() !== (start[s.id] ?? "").trim());

  const generate = async () => {
    setNote(null);
    try {
      const lyrics = Object.fromEntries(sections.map((s) => [s.id, text[s.id] ?? ""]));
      const s = await api.makeVocals(songId, base.id, { lyrics });
      onSong(s.takes);
      setNote(`Singing ${filled.length} section${filled.length > 1 ? "s" : ""}. The song updates when it is done; Undo takes it back.`);
    } catch (e) {
      onError(e);
    }
  };
  const pullOut = async () => {
    setNote(null);
    try {
      const s = await api.splitVocals(songId, base.id);
      onSong(s.takes);
      setNote("Looking for singing in the beat. If it finds some, it lands on vocal lanes, switched off.");
    } catch (e) {
      onError(e);
    }
  };

  return (
    <section className="panel" aria-label="Vocals">
      <div className="row-head">
        <Head title="Vocals" info={HELP.studioVocals} />
      </div>
      {have.length > 0 && (
        <p className="muted small">
          {on ? (
            "The vocals are on: the player, the mix and every export include them. The switch is on the Vocals track."
          ) : (
            <>
              The vocals are off: the player, the mix, the stems and every export are the instrumental.{" "}
              <a href={api.exportUrl(songId, base.id, "wav")} download>
                Export instrumental (WAV)
              </a>
            </>
          )}
        </p>
      )}

      <p className="muted small">
        One box per section of this song, in order. Write the lead's words; a section left empty has no lead. Ad-libs and vocalisms follow
        the vocal plan in Arrange, if the Brief has them on.
      </p>
      <div className="lyrics">
        {sections.map((s, i) => {
          const a = firsts[i];
          const b = a + s.bars - 1;
          const same = sections.slice(0, i).find((o) => o.kind === s.kind && o.bars === s.bars && (text[o.id] ?? "").trim());
          return (
            <div className="lyr" key={s.id}>
              <div className="lyr-head">
                <strong>{label(s)}</strong>
                <span className="muted small">
                  bars {a}–{b} · {WORDY.has(s.kind) ? `about ${s.bars} lines, one per bar` : "usually no lead"}
                </span>
                {same && !(text[s.id] ?? "").trim() && (
                  <button type="button" className="link small" onClick={() => setText({ ...text, [s.id]: text[same.id] })}>
                    Same words as {label(same)}, bars {firsts[sections.indexOf(same)]}
                  </button>
                )}
              </div>
              <textarea
                rows={Math.min(8, Math.max(2, Math.ceil(s.bars / 2)))}
                maxLength={2000}
                aria-label={`Lyrics, ${label(s)} bars ${a} to ${b}`}
                placeholder={WORDY.has(s.kind) ? `${label(s)} lyrics, one line per bar. Empty: no lead here.` : "Empty: no lead here."}
                value={text[s.id] ?? ""}
                onChange={(e) => setText({ ...text, [s.id]: e.target.value })}
              />
            </div>
          );
        })}
      </div>
      <button
        type="button"
        className="primary big"
        disabled={busy || working || !meta.vocals.available || filled.length === 0}
        onClick={() => void generate()}
      >
        {have.length > 0 ? "Generate vocals again" : "Generate vocals"}
      </button>
      {changed && (
        <p className="small">
          <button type="button" className="link" onClick={() => setText(start)}>
            Reset the words
          </button>
        </p>
      )}
      {!meta.vocals.available && <p className="check drift">{meta.vocals.why}</p>}
      {meta.vocals.available && filled.length === 0 && <p className="muted small">Write words in at least one section.</p>}
      {working && <p className="muted small">An edit is being made; generate once it is done.</p>}
      {note && <p className="check ok">{note}</p>}
      {have.length === 0 && (
        <p className="muted small">
          Singing already inside the beat?{" "}
          <button type="button" className="link" disabled={busy || working} onClick={() => void pullOut()}>
            Pull it out onto vocal lanes
          </button>{" "}
          and switch it off for an instrumental. It needs the engine.
        </p>
      )}
    </section>
  );
}
