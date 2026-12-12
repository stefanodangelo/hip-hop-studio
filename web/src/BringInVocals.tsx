import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { Field, Head, Seg } from "./controls";
import { HELP } from "./help";
import type { Asset, Meta, Take, VocalAnalysis } from "./types";

type Props = {
  songId: string;
  meta: Meta;
  base: Take;
  total: number;
  assets: Asset[];
  busy: boolean;
  /** an edit is being made on top of this version */
  working: boolean;
  onUpload: (f: File) => Promise<Asset | undefined>;
  onSong: (takes: Take[]) => void;
  onError: (e: unknown) => void;
};

/** A voice from another file, on a vocal lane: the file is looked at first, then placed. */
export default function BringInVocals({ songId, meta, base, total, assets, busy, working, onUpload, onSong, onError }: Props) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [asset, setAsset] = useState("");
  const [mode, setMode] = useState<"song" | "vocals">("song");
  const [found, setFound] = useState<(VocalAnalysis & { take: string }) | null>(null);
  const [looking, setLooking] = useState(false);
  const [lane, setLane] = useState("lead");
  const [srcBar, setSrcBar] = useState(1);
  const [dstBar, setDstBar] = useState(1);
  const [range, setRange] = useState<{ from: number; to: number } | null>(null);
  const [fileBpm, setFileBpm] = useState("");
  const [firstBeat, setFirstBeat] = useState(0);
  const [nudge, setNudge] = useState(0);
  const [gain, setGain] = useState(0);
  const [pitch, setPitch] = useState(0);
  const [replace, setReplace] = useState(true);
  const [note, setNote] = useState<string | null>(null);
  const asked = useRef(0);
  const files = assets.filter((a) => a.kind === "song" || a.kind === "vocal");

  const look = async () => {
    const mine = ++asked.current;
    setFound(null);
    setNote(null);
    if (!asset) return;
    setLooking(true);
    try {
      const a = await api.analyseVocals(songId, base.id, { asset, mode });
      if (mine !== asked.current) return;
      setFound({ ...a, take: base.id });
      setFileBpm(String(Math.round(a.file_bpm * 100) / 100));
      setFirstBeat(Math.round(a.first_beat_s * 1000) / 1000);
      setDstBar(a.dst_bar);
      setSrcBar(1);
      setRange(null);
      setNudge(0);
      setPitch(0);
    } catch (e) {
      onError(e);
    } finally {
      if (mine === asked.current) setLooking(false);
    }
  };
  // a new file or kind is looked at straight away; a new version of the song waits to be asked
  useEffect(() => {
    void look();
  }, [asset, mode]); // eslint-disable-line react-hooks/exhaustive-deps
  // the "placing" line is only true until the edit ends, well or not
  useEffect(() => {
    if (!working) setNote(null);
  }, [base.id, working]);

  const stale = !!found && found.take !== base.id;
  const needsSeparator = mode === "song" && !meta.separation.ready;

  const place = async () => {
    if (!found) return;
    setNote(null);
    try {
      const s = await api.importVocals(songId, base.id, {
        asset,
        mode,
        lane,
        first_beat_s: firstBeat,
        // an untouched tempo goes back exactly, so a file on this beat is not stretched by rounding
        file_bpm: fileBpm === String(Math.round(found.file_bpm * 100) / 100) ? found.file_bpm : Number(fileBpm),
        src_bar: srcBar,
        dst_bar: dstBar,
        src_from: range?.from ?? null,
        src_to: range?.to ?? null,
        nudge_ms: nudge,
        gain_db: gain,
        pitch,
        replace,
      });
      onSong(s.takes);
      setNote(mode === "song" ? "Isolating the vocals and placing them. The song updates when it is done." : "Placing the vocals.");
    } catch (e) {
      onError(e);
    }
  };
  const number = (v: string, lo: number, hi: number) => Math.max(lo, Math.min(hi, Number(v) || lo));

  return (
    <section className="panel" aria-label="Bring in vocals">
      <Head title="Bring in vocals" info={HELP.bringVocals} />
      <div className="row">
        <select aria-label="Vocal file" value={asset} onChange={(e) => setAsset(e.target.value)}>
          <option value="">Choose a file…</option>
          {files.map((a) => (
            <option key={a.name} value={a.name}>
              {a.name} ({Math.round(a.duration_s)} s)
            </option>
          ))}
        </select>
        <button type="button" className="btn" onClick={() => fileRef.current?.click()}>
          Upload…
        </button>
        <input
          ref={fileRef}
          type="file"
          accept="audio/*,.wav,.flac,.mp3,.ogg,.aiff,.aif"
          hidden
          aria-label="Upload a file with vocals"
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (f) void onUpload(f).then((a) => a && setAsset(a.name));
          }}
        />
      </div>
      <Field label="The file is" info={HELP.vocalMode}>
        <Seg
          value={mode}
          options={[
            { id: "song", label: "A full song" },
            { id: "vocals", label: "Just vocals" },
          ]}
          onChange={setMode}
        />
      </Field>
      {mode === "song" && meta.separation.method !== "roformer" && <p className="check drift">⚠ {meta.separation.why}</p>}
      {looking && <p className="muted small">Listening to the file…</p>}
      {stale && (
        <p className="small">
          The song has changed since this file was looked at.{" "}
          <button type="button" className="link" onClick={() => void look()}>
            Look again
          </button>
        </p>
      )}

      {found && !stale && (
        <>
          <p className={`check ${found.status === "on_beat" || found.status === "vocals" ? "ok" : "drift"}`} aria-live="polite">
            {found.message}
          </p>
          <div className="row">
            <Field label="Lane" info={HELP.vocalLane}>
              <select aria-label="Vocal lane" value={lane} onChange={(e) => setLane(e.target.value)}>
                {meta.vocals.layers.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.label}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="File bar" info={HELP.vocalBars}>
              <input type="number" aria-label="File bar" min={1} max={found.file_bars} value={srcBar} onChange={(e) => setSrcBar(number(e.target.value, 1, 512))} />
            </Field>
            <Field label="Lands on song bar" info={HELP.vocalBars}>
              <input type="number" aria-label="Lands on song bar" min={1} max={total} value={dstBar} onChange={(e) => setDstBar(number(e.target.value, 1, total))} />
            </Field>
          </div>
          <label className="check-row small">
            <input
              type="checkbox"
              checked={!!range}
              onChange={(e) => {
                const on = e.target.checked;
                setRange(on ? { from: 1, to: Math.min(8, found.file_bars) } : null);
                if (on) setSrcBar(1);
              }}
            />
            Only some bars of the file
          </label>
          {range && (
            <div className="row">
              <Field label="From file bar" info={HELP.vocalRange}>
                <input
                  type="number"
                  aria-label="From file bar"
                  min={1}
                  max={found.file_bars}
                  value={range.from}
                  onChange={(e) => {
                    const from = number(e.target.value, 1, found.file_bars);
                    setRange({ from, to: Math.max(from, range.to) });
                    setSrcBar(from); // the first bar taken is the one that lands on the song bar
                  }}
                />
              </Field>
              <Field label="To file bar" info={HELP.vocalRange}>
                <input type="number" aria-label="To file bar" min={range.from} max={found.file_bars} value={range.to} onChange={(e) => setRange({ ...range, to: number(e.target.value, range.from, found.file_bars) })} />
              </Field>
            </div>
          )}
          <div className="row">
            <Field label="Fine timing" info={HELP.vocalNudge} hint="ms">
              <input type="number" aria-label="Fine timing in milliseconds" min={-4000} max={4000} step={5} value={nudge} onChange={(e) => setNudge(Math.max(-4000, Math.min(4000, Number(e.target.value) || 0)))} />
            </Field>
            <Field label="Level" info={HELP.vocalLevel} hint={`${gain} dB`}>
              <input type="range" aria-label="Vocal level" min={-24} max={12} value={gain} onChange={(e) => setGain(Number(e.target.value))} />
            </Field>
            <Field label="Pitch" info={HELP.vocalPitch} hint={found.key ? `file ${found.key}, song ${found.song_key}` : undefined}>
              <select aria-label="Pitch shift" value={pitch} onChange={(e) => setPitch(Number(e.target.value))}>
                {Array.from({ length: 13 }, (_x, i) => i - 6).map((n) => (
                  <option key={n} value={n}>
                    {n === 0 ? "As recorded" : `${n > 0 ? "+" : ""}${n} semitones`}
                    {n !== 0 && n === found.semitones ? " (matches the key)" : ""}
                  </option>
                ))}
              </select>
            </Field>
          </div>
          <Field label="Where the lane already has a voice" info={HELP.vocalOver}>
            <Seg
              value={replace ? "replace" : "add"}
              options={[
                { id: "replace", label: "Replace" },
                { id: "add", label: "Add on top" },
              ]}
              onChange={(v) => setReplace(v === "replace")}
            />
          </Field>
          <details>
            <summary className="small">Fix the file's tempo or first bar</summary>
            <div className="row">
              <label className="field">
                <span className="field-label">File BPM</span>
                <input type="number" aria-label="File BPM" min={30} max={400} step={0.01} value={fileBpm} onChange={(e) => setFileBpm(e.target.value)} />
              </label>
              <label className="field">
                <span className="field-label">Its first bar, seconds</span>
                <input type="number" aria-label="File first bar" step={0.01} value={firstBeat} onChange={(e) => setFirstBeat(Number(e.target.value) || 0)} />
              </label>
            </div>
          </details>
          <button type="button" className="primary" disabled={busy || working || needsSeparator || !(Number(fileBpm) >= 30)} onClick={() => void place()}>
            {mode === "song" ? "Isolate and place" : "Place the vocals"}
          </button>
          {working && <p className="muted small">An edit is being made; place these once it is done.</p>}
        </>
      )}
      {note && <p className="check ok">{note}</p>}
    </section>
  );
}
