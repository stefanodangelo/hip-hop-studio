import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { Head } from "./controls";
import { HELP } from "./help";
import type { ImportAnalysis, Meta, Song } from "./types";

const AUDIO = "audio/*,.wav,.flac,.mp3,.ogg,.aiff,.aif";

type PickProps = {
  meta: Meta;
  onCreated: (song: Song, file: string) => Promise<void>;
  onError: (e: unknown) => void;
};

/** Step one of an import: the file, its name and a subgenre. */
export function ImportPick({ meta, onCreated, onError }: PickProps) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [subgenre, setSubgenre] = useState("trap");
  const [sending, setSending] = useState(false);

  const upload = async () => {
    if (!file) return;
    setSending(true);
    try {
      const made = await api.newImport(file, title, subgenre);
      await onCreated(made.song, made.file);
    } catch (e) {
      onError(e);
    } finally {
      setSending(false);
    }
  };

  return (
    <section className="panel" aria-label="Import a song">
      <Head title="Import a song" info={HELP.importSong} />
      <label className="field">
        <span className="field-label">Audio file (up to 10 minutes)</span>
        <input type="file" accept={AUDIO} aria-label="Song file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </label>
      <label className="field">
        <span className="field-label">Name</span>
        <input type="text" aria-label="Song name" maxLength={80} placeholder={file?.name.replace(/\.[^.]+$/, "") ?? "The file's name"} value={title} onChange={(e) => setTitle(e.target.value)} />
      </label>
      <label className="field">
        <span className="field-label">Subgenre</span>
        <select aria-label="Subgenre of the song" value={subgenre} onChange={(e) => setSubgenre(e.target.value)}>
          {meta.subgenres.map((g) => (
            <option key={g.id} value={g.id}>
              {g.label}
            </option>
          ))}
        </select>
      </label>
      <p className="muted small">The subgenre only words what the engine is told when it redoes part of the song later.</p>
      <button type="button" className="primary" disabled={!file || sending} onClick={() => void upload()}>
        {sending ? "Uploading…" : "Upload and check the grid"}
      </button>
    </section>
  );
}

type GridProps = {
  meta: Meta;
  songId: string;
  file: string;
  onStarted: (song: Song) => void;
  onError: (e: unknown) => void;
};

const round = (x: number) => Math.round(x * 1000) / 1000;

/** Step two: what the app read from the file, checked by ear against a click and corrected. */
export function ImportGrid({ meta, songId, file, onStarted, onError }: GridProps) {
  const [found, setFound] = useState<ImportAnalysis | null>(null);
  const [bpm, setBpm] = useState("");
  const [first, setFirst] = useState(0);
  const [reading, setReading] = useState(true);
  const [starting, setStarting] = useState(false);
  const asked = useRef(0);

  const read = async (hint?: number) => {
    const mine = ++asked.current;
    setReading(true);
    try {
      const a = await api.importAnalysis(songId, file, hint);
      if (mine !== asked.current) return;
      setFound(a);
      setBpm(String(a.bpm));
      setFirst(a.first_beat_s);
    } catch (e) {
      onError(e);
    } finally {
      if (mine === asked.current) setReading(false);
    }
  };
  useEffect(() => {
    void read();
  }, [songId, file]); // eslint-disable-line react-hooks/exhaustive-deps

  const tempo = Number(bpm);
  const good = tempo >= 60 && tempo <= 200;
  const beat = good ? 60 / tempo : 0;
  const move = (by: number) => setFirst((x) => round(Math.max(0, x + by)));
  const bars = found && good ? Math.max(0, Math.ceil(((found.duration_s - first) * tempo) / 240 - 0.05)) : 0;

  const start = async () => {
    setStarting(true);
    try {
      onStarted(await api.runImport(songId, { file, bpm: tempo, first_beat_s: first }));
    } catch (e) {
      onError(e);
      setStarting(false);
    }
  };

  return (
    <section className="panel" aria-label="Check the grid">
      <Head title="Check the grid" info={HELP.importGrid} />
      {!found ? (
        <p className="muted">{reading ? "Listening to the file…" : "The file could not be read."}</p>
      ) : (
        <>
          <p>
            About <strong>{found.bpm} BPM</strong>, first bar at <strong>{found.first_beat_s.toFixed(2)} s</strong>,{" "}
            <strong>{found.key}</strong>, {found.bars} bars.
          </p>
          {found.bpm_confidence < 0.3 && <p className="check drift">⚠ The tempo is a guess. Listen carefully and correct it.</p>}
          {found.notes.map((n) => (
            <p key={n} className="check drift">
              ⚠ {n}
            </p>
          ))}

          <div className="row">
            <label className="field">
              <span className="field-label">BPM</span>
              <input type="number" aria-label="BPM" min={60} max={200} step={0.01} value={bpm} onChange={(e) => setBpm(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">First bar at (seconds)</span>
              <input type="number" aria-label="First bar at" min={0} step={0.01} value={first} onChange={(e) => setFirst(Math.max(0, Number(e.target.value) || 0))} />
            </label>
          </div>
          <div className="actions">
            <button type="button" disabled={!good || tempo / 2 < 60 || reading} onClick={() => void read(tempo / 2)}>
              ÷2
            </button>
            <button type="button" disabled={!good || tempo * 2 > 200 || reading} onClick={() => void read(tempo * 2)}>
              ×2
            </button>
            <button type="button" disabled={!good || reading} onClick={() => void read(tempo)}>
              Find the first bar for this tempo
            </button>
          </div>
          <div className="actions" role="group" aria-label="Move the first bar">
            <button type="button" disabled={!good} onClick={() => move(-beat)}>
              − 1 beat
            </button>
            <button type="button" disabled={!good} onClick={() => move(beat)}>
              + 1 beat
            </button>
            <button type="button" onClick={() => move(-0.01)}>
              − 10 ms
            </button>
            <button type="button" onClick={() => move(0.01)}>
              + 10 ms
            </button>
          </div>

          <p className="small">The first 16 bars with a click on each beat:</p>
          {good && <audio controls preload="none" aria-label="Grid preview" src={api.importPreviewUrl(songId, file, tempo, first)} />}
          <p className="muted small">
            {bars} bars{bars > meta.arrangement.max_total_bars ? `, over the ${meta.arrangement.max_total_bars} a song can have` : ""}. The tempo is
            rounded to a whole BPM, stretching the audio if needed. Anything before the first bar is kept.
          </p>
          {meta.separation.method !== "roformer" && <p className="check drift">⚠ Vocals: {meta.separation.why}</p>}
          <button type="button" className="primary big" disabled={!good || reading || starting || bars > meta.arrangement.max_total_bars} onClick={() => void start()}>
            {starting ? "Starting…" : "Import"}
          </button>
        </>
      )}
    </section>
  );
}
