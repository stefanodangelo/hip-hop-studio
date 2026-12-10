import { api } from "./api";
import type { Meta, Take } from "./types";

type Props = {
  songId: string;
  take: Take;
  formats: Meta["export_formats"];
  onRate: (rating: "keep" | "discard" | null) => void;
  onDelete: () => void;
};

export default function TakeCard({ songId, take, formats, onRate, onDelete }: Props) {
  const check = take.analysis?.key_check;
  const notes = take.analysis?.notes ?? [];
  const busy = take.status === "queued" || take.status === "running";

  return (
    <article className={`take ${take.rating ?? ""} ${take.status}`}>
      <header>
        <strong>Take {take.number}</strong>
        <span className="muted">seed {take.seed}</span>
        {take.status === "queued" && <span className="badge">Waiting</span>}
        {take.status === "running" && <span className="badge running">Making it…</span>}
        {take.status === "failed" && <span className="badge bad">Failed</span>}
        {take.rating === "keep" && <span className="badge keep">Kept</span>}
        {take.rating === "discard" && <span className="badge">Discarded</span>}
      </header>

      {take.status === "failed" && <p className="error">{take.error}</p>}
      {busy && <div className="bar" aria-hidden />}

      {take.status === "ok" && (
        <>
          <audio controls preload="metadata" src={api.audioUrl(songId, take.id)} />
          <p className="muted small">
            {take.duration_s ? `${take.duration_s.toFixed(1)} s` : ""}
            {take.seconds ? ` · made in ${Math.round(take.seconds)} s` : ""}
            {take.key ? ` · asked ${take.key}` : ""}
          </p>
          {check && (
            <p className={`check ${check.verdict}`}>
              {check.verdict === "drift" ? "⚠ " : "✓ "}
              {check.message}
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
            {formats.map((f) => (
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
