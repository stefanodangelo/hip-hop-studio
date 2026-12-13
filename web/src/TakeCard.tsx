import { useRef, useState } from "react";
import { api } from "./api";
import { Info } from "./controls";
import { Icon, usePeaks, Wave } from "./daw";
import { HELP } from "./help";
import type { Meta, Take } from "./types";

type Props = {
  songId: string;
  take: Take;
  version?: string;
  stale?: boolean;
  bpm?: number;
  onTime?: (seconds: number | null) => void;
  formats: Meta["export_formats"];
  /** Show the stems and file downloads. Arrange plays song takes; Export is where they are downloaded. */
  downloads?: boolean;
  onRate: (rating: "keep" | "discard" | null) => void;
  onDelete: () => void;
};

export default function TakeCard({ songId, take, version, stale, onTime, formats, downloads = true, onRate, onDelete }: Props) {
  const check = take.analysis?.key_check;
  const checkB = take.analysis?.key_check_b;
  const notes = [...(take.analysis?.notes ?? []), ...(take.analysis?.draft_notes ?? [])];
  const splitWarnings = take.split?.warnings ?? [];
  const switches = take.tempo_map && take.tempo_map.length > 1 ? take.tempo_map.slice(1) : [];
  const busy = take.status === "queued" || take.status === "running" || take.status === "processing";
  const song = take.kind === "song";
  const audioRef = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [pos, setPos] = useState(0);
  const [dur, setDur] = useState(take.duration_s ?? 0);
  const peaks = usePeaks(songId, take.id, take.status === "ok");
  const clock = (x: number) => `${Math.floor(x / 60)}:${String(Math.floor(x % 60)).padStart(2, "0")}`;
  const toggle = () => {
    const el = audioRef.current;
    if (!el) return;
    if (el.paused) void el.play().catch(() => undefined);
    else el.pause();
  };

  return (
    <article className={`take lane-take ${take.rating ?? ""} ${take.status}`}>
      <header>
        <strong>{song ? "Song take" : "Take"} {take.number}</strong>
        <span className="muted">seed {take.seed}</span>
        <Info about="this take" text={HELP.take} />
        {take.status === "queued" && <span className="badge">Waiting</span>}
        {take.status === "running" && <span className="badge running">Making it…</span>}
        {take.edit && (
          <span className="badge">
            {take.edit.label}, {take.edit.start_bar === take.edit.end_bar ? `bar ${take.edit.start_bar}` : `bars ${take.edit.start_bar}–${take.edit.end_bar}`}
          </span>
        )}
        {take.status === "processing" && <span className="badge running">Locking to the grid…</span>}
        {take.status === "failed" && <span className="badge bad">Failed</span>}
        {take.analysis?.sample?.practice_only && <span className="badge bad" title="Uses an uploaded sample">Practice only</span>}
        {(take.muted ?? []).some((x) => ["lead", "adlibs", "vocalisms"].includes(x)) && (
          <span className="badge keep" title="Vocals are muted, so this exports as the instrumental">Instrumental</span>
        )}
        {take.rating === "keep" && <span className="badge keep">Kept</span>}
        {take.rating === "discard" && <span className="badge">Discarded</span>}
      </header>

      {take.status === "failed" && <p className="error">{take.error}</p>}
      {busy && <div className="bar" aria-hidden />}

      {take.status === "ok" && (
        <>
          <div className="take-player">
            <button type="button" className="t-play small-play" aria-label={`${playing ? "Pause" : "Play"} ${song ? "song take" : "take"} ${take.number}`} onClick={toggle}>
              <Icon name={playing ? "pause" : "play"} size={15} />
            </button>
            <div
              className="take-wave"
              role="slider"
              tabIndex={0}
              aria-label={`Position in take ${take.number}`}
              aria-valuemin={0}
              aria-valuemax={Math.round(dur)}
              aria-valuenow={Math.round(pos)}
              onClick={(e) => {
                const el = audioRef.current;
                const r = e.currentTarget.getBoundingClientRect();
                if (el && dur) el.currentTime = ((e.clientX - r.left) / r.width) * dur;
              }}
              onKeyDown={(e) => {
                const el = audioRef.current;
                if (!el) return;
                if (e.key === "ArrowRight") el.currentTime = Math.min(dur, el.currentTime + 2);
                else if (e.key === "ArrowLeft") el.currentTime = Math.max(0, el.currentTime - 2);
                else if (e.key === " " || e.key === "Enter") {
                  e.preventDefault();
                  toggle();
                }
              }}
            >
              <Wave values={peaks?.mix} color={song ? "#5ec4b6" : "#f2a93b"} />
              <span className="take-progress" style={{ width: dur ? `${(pos / dur) * 100}%` : 0 }} />
            </div>
            <span className="muted small mono">
              {clock(pos)} / {clock(dur)}
            </span>
            <audio
              ref={audioRef}
              preload="metadata"
              src={api.audioUrl(songId, take.id, version)}
              onLoadedMetadata={(e) => setDur(e.currentTarget.duration || take.duration_s || 0)}
              onTimeUpdate={(e) => {
                setPos(e.currentTarget.currentTime);
                onTime?.(e.currentTarget.currentTime);
              }}
              onPlay={() => setPlaying(true)}
              onPause={() => {
                setPlaying(false);
                onTime?.(null);
              }}
              onEnded={() => {
                setPlaying(false);
                onTime?.(null);
              }}
            />
          </div>
          <p className="muted small">
            {take.duration_s ? `${take.duration_s.toFixed(1)} s` : ""}
            {take.seconds ? ` · made in ${Math.round(take.seconds)} s` : ""}
            {take.key ? ` · asked ${take.key}` : ""}
          </p>
          {song && take.bars && (
            <p className="muted small">
              {take.bars} bars, exactly. Events are applied when you play or export.
              {take.grid?.locked
                ? ` Tempo ${take.grid.est_bpm.toFixed(1)} → ${take.bpm ?? ""} BPM, drift ${Math.round(take.grid.drift_ms)} ms.`
                : ""}
            </p>
          )}
          {song && take.grid && !take.grid.locked && (
            <p className="check drift">⚠ Could not lock to the grid: {take.grid.notes.join(" ") || "no clear beat found."}</p>
          )}
          {song && take.grid?.locked && take.grid.notes.map((n) => (
            <p key={n} className="check drift">
              ⚠ {n}
            </p>
          ))}
          {song && stale && (
            <p className="check drift">
              ⚠ The sections changed after this take was made. Events still land on their bars, but the
              music underneath follows the old layout.
            </p>
          )}
          {switches.length > 0 && (
            <p className="muted small">
              Tempo changes: {take.tempo_map?.map(([bar, bpm]) => `bar ${bar}: ${Math.round(bpm)} BPM`).join(", ")}.
            </p>
          )}
          {take.engine === "minimax-api" && take.split && (
            <p className="muted small">
              MiniMax draft, split into lanes ({take.split.method}). Lanes add up to the draft within {take.split.leftover_pct}%
              {take.split.vocal_fit_pct !== undefined ? `, vocal match ${Math.round(take.split.vocal_fit_pct)}%` : ""}.
            </p>
          )}
          {splitWarnings.map((w) => (
            <p key={w} className="check drift">
              ⚠ {w}
            </p>
          ))}
          {check && (
            <p className={`check ${check.verdict}`}>
              {check.verdict === "ok" ? "✓ " : "⚠ "}
              {take.edit?.kind === "beat_switch" ? "First beat: " : ""}
              {check.message}
            </p>
          )}
          {checkB && (
            <p className={`check ${checkB.verdict}`}>
              {checkB.verdict === "ok" ? "✓ " : "⚠ "}
              New beat: {checkB.message}
            </p>
          )}
          {notes.map((n) => (
            <p key={n} className="check drift">
              ⚠ {n}
            </p>
          ))}
          <div className="actions">
            <button
              type="button"
              className={take.rating === "keep" ? "on" : ""}
              onClick={() => onRate(take.rating === "keep" ? null : "keep")}
            >
              {take.rating === "keep" ? "Kept ✓" : "Keep"}
            </button>
            <button
              type="button"
              className={take.rating === "discard" ? "on" : ""}
              onClick={() => onRate(take.rating === "discard" ? null : "discard")}
            >
              Discard
            </button>
            <span className="spacer" />
            {song && downloads && (
              <a className="btn" href={api.stemsUrl(songId, take.id)} download>
                Stems
              </a>
            )}
            {downloads && formats.map((f) => (
              <a key={f} className="btn" href={api.exportUrl(songId, take.id, f)} download>
                {f.toUpperCase()}
              </a>
            ))}
          </div>
        </>
      )}

      <details>
        <summary>Prompt used</summary>
        <p className="caption">{take.caption}</p>
      </details>
      {!busy && (
        <button type="button" className="link danger" onClick={onDelete}>
          Delete take
        </button>
      )}
    </article>
  );
}
