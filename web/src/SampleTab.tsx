import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { Field, Head, Seg } from "./controls";
import { HELP } from "./help";
import type { Brief, Meta, SampleState } from "./types";

type Props = {
  songId: string;
  meta: Meta;
  onBrief: (b: Brief) => void;
  onUpload: (f: File) => Promise<void>;
  onError: (e: unknown) => void;
};

const pct = (x: number) => `${Math.round(x * 100)}%`;

export default function SampleTab({ songId, meta, onBrief, onUpload, onError }: Props) {
  const [st, setSt] = useState<SampleState | null>(null);
  const [desc, setDesc] = useState("");
  const [count, setCount] = useState(2);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const info = meta.sample;

  const take = useCallback(
    (s: SampleState) => {
      setSt(s);
      onBrief(s.brief);
      setDesc((d) => d || s.sample.description);
    },
    [onBrief],
  );
  const run = useCallback(
    async (fn: () => Promise<SampleState>) => {
      setBusy(true);
      try {
        take(await fn());
      } catch (e) {
        onError(e);
      } finally {
        setBusy(false);
      }
    },
    [take, onError],
  );

  useEffect(() => {
    api.sample(songId).then(take).catch(onError);
  }, [songId]); // eslint-disable-line react-hooks/exhaustive-deps

  // poll while samples are being made
  const pending = st?.generating.pending ?? 0;
  useEffect(() => {
    if (!pending) return;
    const t = window.setInterval(() => api.sample(songId).then(take).catch(onError), 1500);
    return () => window.clearInterval(t);
  }, [pending, songId, take, onError]);

  if (!st) return <p className="muted">Loading…</p>;
  const sp = st.sample;
  const active = sp.mode !== "none" && !!sp.file;
  const patch = (p: Record<string, unknown>) => void run(() => api.sampleConfig(songId, p));
  const [keyRoot, keyMode] = (sp.key ?? sp.detected_key ?? "A minor").split(" ");
  const setKey = (root: string, mode: string) => patch({ key: `${root} ${mode}` });
  const low = (c: number) => c < 0.45;

  return (
    <div className="sample">
      <section className="panel">
        <Head title="1 · Load a loop" info={HELP.loadLoop} />
        <p className="muted small">
          In sample mode the loop sets the harmony and the tempo. The AI builds the drums and 808 around it.
        </p>
        <div className="row">
          <select
            aria-label="Sample file"
            value={sp.file ?? ""}
            disabled={busy}
            onChange={(e) => e.target.value && void run(() => api.sampleSelect(songId, e.target.value))}
          >
            <option value="">Choose a file…</option>
            {st.files.map((f) => (
              <option key={f.name} value={f.name}>
                {f.name} ({f.duration_s.toFixed(1)} s)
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
            aria-label="Upload a sample"
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f)
                void onUpload(f).then(() => api.sample(songId).then(take).catch(onError));
            }}
          />
        </div>
        <Field label="Or make one with AI" info={HELP.makeSample} hint="an original loop, so it is safe to release">
          <textarea
            rows={2}
            aria-label="Describe the sample"
            maxLength={300}
            value={desc}
            placeholder="e.g. 1970s soul, warm strings, vinyl"
            onChange={(e) => setDesc(e.target.value)}
          />
        </Field>
        <div className="row">
          <Seg value={count} options={[1, 2, 3].map((n) => ({ id: n, label: String(n) }))} onChange={setCount} />
          <button
            type="button"
            disabled={busy || pending > 0 || !info.can_generate || !desc.trim()}
            onClick={() => void run(() => api.sampleGenerate(songId, desc, count))}
          >
            {pending > 0 ? `Making ${pending}…` : `Make ${count} sample${count > 1 ? "s" : ""}`}
          </button>
        </div>
        {!info.can_generate && <p className="muted small">Making samples needs the ACE-Step API engine.</p>}
        {st.generating.error && <p className="error">{st.generating.error}</p>}
        <p className="muted small">The tempo and key of the Brief come from the sample once you pick one.</p>
      </section>

      {active && (
        <>
          <section className="panel">
            <Head title="2 · Pick the loop and match it" info={HELP.matchLoop} />
            <Field label="Loop length" info={HELP.loopLength} hint="bars of the sample as recorded">
              <Seg
                value={sp.loop_bars}
                options={info.loop_bars.map((n) => ({ id: n, label: `${n} bar${n > 1 ? "s" : ""}` }))}
                onChange={(n) => patch({ loop_bars: n })}
              />
            </Field>
            <Field label="Starts at" info={HELP.loopStart} hint={`seconds into the file, ${sp.duration_s.toFixed(1)} s long`}>
              <div className="row">
                <input
                  type="number"
                  aria-label="Loop start in seconds"
                  min={0}
                  step={0.01}
                  value={sp.loop_start_s}
                  onChange={(e) => patch({ loop_start_s: Math.max(0, Number(e.target.value) || 0) })}
                />
                <button type="button" className="link" onClick={() => patch({ loop_start_s: sp.loops[String(sp.loop_bars)] ?? 0 })}>
                  Use the suggestion
                </button>
              </div>
            </Field>
            <p className="small">
              Detected tempo {sp.detected_bpm?.toFixed(1)} BPM{" "}
              <span className={low(sp.bpm_confidence) ? "check drift" : "muted"}>({pct(sp.bpm_confidence)} sure)</span>, key{" "}
              {sp.detected_key} <span className={low(sp.key_confidence) ? "check drift" : "muted"}>({pct(sp.key_confidence)} sure)</span>.
            </p>
            <div className="row">
              <Field label="Tempo is really" info={HELP.sampleTempo} hint="fix a wrong detection">
                <input
                  type="number"
                  aria-label="Tempo of the sample"
                  min={30}
                  max={300}
                  step={0.5}
                  value={sp.bpm_source ?? sp.detected_bpm ?? ""}
                  onChange={(e) => patch({ bpm_source: Number(e.target.value) || null })}
                />
              </Field>
              <Field label="Key is really" info={HELP.sampleKey}>
                <div className="row">
                  <select aria-label="Key root" value={keyRoot} onChange={(e) => setKey(e.target.value, keyMode)}>
                    {info.key_roots.map((r) => (
                      <option key={r}>{r}</option>
                    ))}
                  </select>
                  <select aria-label="Key mode" value={keyMode} onChange={(e) => setKey(keyRoot, e.target.value)}>
                    <option>minor</option>
                    <option>major</option>
                  </select>
                </div>
              </Field>
            </div>
            <Field label="Time" info={HELP.sampleTime} hint="a 70 BPM loop under a 140 BPM half-time beat is Double">
              <Seg value={sp.time} options={info.times} onChange={(time) => patch({ time })} />
            </Field>
            <Field label="Song tempo" info={HELP.songTempo} hint="leave empty to follow the sample; up to about 12% away">
              <input
                type="number"
                aria-label="Song tempo"
                min={60}
                max={200}
                placeholder={st.plan ? String(Math.round(st.plan.source_bpm * st.plan.factor)) : ""}
                value={sp.bpm ?? ""}
                onChange={(e) => patch({ bpm: Number(e.target.value) || null })}
              />
            </Field>
          </section>

          <section className="panel">
            <Head title="3 · Clean and flip" info={HELP.cleanFlip} />
            <Field label="Clean" info={HELP.clean}>
              <Seg value={sp.clean} options={info.cleans} onChange={(clean) => patch({ clean })} />
            </Field>
            <Field label="Flip" info={HELP.flip}>
              <Seg value={sp.flip} options={info.flips} onChange={(flip) => patch({ flip })} />
            </Field>
            <Field label={`Pitch ${sp.pitch > 0 ? "+" : ""}${sp.pitch} semitones`} info={HELP.pitch}>
              <input
                type="range"
                aria-label="Pitch in semitones"
                min={-12}
                max={12}
                value={sp.pitch}
                onChange={(e) => patch({ pitch: Number(e.target.value) })}
              />
            </Field>
          </section>

          <section className="panel">
            <Head title="Your song" info={HELP.yourSong} />
            {st.error ? (
              <p className="check drift">{st.error}</p>
            ) : (
              st.plan && (
                <p aria-live="polite">
                  <strong>
                    {st.plan.song_bpm} BPM · {st.plan.key}
                  </strong>
                  {" · "}the loop lasts {st.plan.bars_per_loop} bar{st.plan.bars_per_loop > 1 ? "s" : ""}
                  {Math.abs(st.plan.stretch_pct) >= 0.1 ? `, stretched ${st.plan.stretch_pct}%` : ""}.
                </p>
              )
            )}
            {st.plan?.warnings.map((w) => (
              <p key={w} className="check drift">
                ⚠ {w}
              </p>
            ))}
            {st.plan && st.preview_key && (
              <audio controls preload="none" src={api.samplePreviewUrl(songId, st.preview_key)} aria-label="Loop preview" />
            )}
            {sp.practice_only ? (
              <p className="check drift">
                Practice only: an uploaded sample needs permission from the owners of the recording and of the composition before you
                release the song. Takes and exports made from it are marked practice only. For a release, make a sample with AI.
              </p>
            ) : (
              <p className="muted small">An AI-made loop is original, so a song built on it is not marked practice only.</p>
            )}
            {!info.can_build && <p className="check drift">{info.why}</p>}
            <p className="muted small">Next: set the sections in the Arrange step and press Make song. Add strings or keys only in the hook from the Studio.</p>
            <button type="button" className="link danger" onClick={() => void run(() => api.sampleClear(songId))}>
              Stop using this sample
            </button>
          </section>
        </>
      )}
    </div>
  );
}
