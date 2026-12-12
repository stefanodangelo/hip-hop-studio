import { Chips, Field, Head, Seg } from "./controls";
import { HELP } from "./help";
import type { Brief, Meta } from "./types";

type Props = { brief: Brief; meta: Meta; onChange: (b: Brief) => void };

export default function BriefForm({ brief, meta, onChange }: Props) {
  const set = (patch: Partial<Brief>) => onChange({ ...brief, ...patch });
  const o = meta.options;

  const pickSubgenre = (id: string) => {
    const preset = meta.presets[id];
    // a new subgenre refills every style field; seed, takes and notes stay yours
    onChange({ ...preset, seed: brief.seed, takes: brief.takes, notes: brief.notes, engine: brief.engine });
  };

  const toggleHat = (id: string) => {
    const has = brief.hats.includes(id);
    if (has && brief.hats.length === 1) return;
    if (!has && brief.hats.length === 2) return set({ hats: [brief.hats[1], id] });
    set({ hats: has ? brief.hats.filter((h) => h !== id) : [...brief.hats, id] });
  };

  const toggleBass = (id: string) => {
    if (id === "none") return set({ bass808: ["none"] });
    const without = brief.bass808.filter((b) => b !== "none");
    const has = without.includes(id);
    const next = has ? without.filter((b) => b !== id) : [...without, id];
    set({ bass808: next.length ? next : ["long"] });
  };

  const toggleInstrument = (id: string) => {
    const has = brief.instruments.includes(id);
    if (!has && brief.instruments.length >= meta.max_instruments) return;
    const next = has ? brief.instruments.filter((i) => i !== id) : [...brief.instruments, id];
    set({ instruments: next, lead: next.includes(brief.lead ?? "") ? brief.lead : (next[0] ?? null) });
  };

  const locked = brief.sample.mode !== "none";
  const mode = brief.key_colour === "soulful_major" ? "major" : "minor";
  const progressions = meta.harmony[mode];
  const pickColour = (key_colour: string) => {
    const next = key_colour === "soulful_major" ? "major" : "minor";
    // a progression belongs to one mode: moving to the other mode lets go of the lock
    const keep = meta.harmony[next].some((p) => p.id === brief.harmony.progression);
    set({ key_colour, harmony: keep ? brief.harmony : { lock: false, progression: null } });
  };
  const toggleLock = (on: boolean) =>
    set({ harmony: { lock: on, progression: brief.harmony.progression ?? (on ? progressions[0].id : null) } });
  const minimax = brief.engine === "minimax";
  const full = brief.instruments.length >= meta.max_instruments;

  return (
    <div className="brief">
      <section>
        <Head title="Style" info={HELP.style} />
        <Field label="Subgenre" info={HELP.subgenre} hint="Picking one fills every field below with a working default">
          <div className="chips">
            {meta.subgenres.map((s) => (
              <button
                key={s.id}
                type="button"
                className={s.id === brief.subgenre ? "on" : ""}
                aria-pressed={s.id === brief.subgenre}
                onClick={() => pickSubgenre(s.id)}
              >
                {s.label}
              </button>
            ))}
          </div>
        </Field>
        <div className="row">
          <Field label="BPM" info={HELP.bpm}>
            <input
              type="number"
              min={60}
              max={200}
              disabled={locked}
              title={locked ? "Set by the sample. Change it in the sample section." : undefined}
              value={brief.bpm}
              onChange={(e) => set({ bpm: Math.min(200, Math.max(60, Number(e.target.value) || 60)) })}
            />
          </Field>
          <Field label="Feel" info={HELP.feel}>
            <Seg value={brief.feel} options={o.feel} onChange={(feel) => set({ feel })} />
          </Field>
        </div>
        <Field label={`Swing ${brief.swing}%`} info={HELP.swing} hint="Boom bap swings; trap and drill stay straight">
          <input
            type="range"
            min={0}
            max={65}
            value={brief.swing}
            onChange={(e) => set({ swing: Number(e.target.value) })}
          />
        </Field>
      </section>

      {locked && (
        <p className="check drift" role="status">
          A sample sets the tempo and key ({brief.sample.file}). Change them in the sample section below. Instruments are added per section in the Edit step.
        </p>
      )}
      <section>
        <Head title="Harmony" info={HELP.harmony} />
        <Field label="Key colour" info={HELP.keyColour} hint="Three moods instead of a chord palette">
          <Seg value={brief.key_colour} options={o.key_colour} disabled={locked} onChange={pickColour} />
        </Field>
        <Field label="Key" info={HELP.key} hint="Auto uses the usual root for the subgenre">
          <select
            disabled={locked}
            value={brief.key_root ?? ""}
            onChange={(e) => set({ key_root: e.target.value || null })}
          >
            <option value="">Auto</option>
            {meta.key_roots.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </Field>
        {!locked && (
          <Field label="Chord lock" info={HELP.chordLock} hint="Optional. Names the chords in the prompt for the whole song. Darkest first">
            <label className="check-row">
              <input
                type="checkbox"
                checked={brief.harmony.lock}
                onChange={(e) => toggleLock(e.target.checked)}
              />{" "}
              Lock the progression
            </label>
            {brief.harmony.lock && (
              <div className="chips">
                {progressions.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    aria-pressed={brief.harmony.progression === p.id}
                    className={brief.harmony.progression === p.id ? "on" : ""}
                    title={p.label}
                    onClick={() => set({ harmony: { lock: true, progression: p.id } })}
                  >
                    {p.roman}
                  </button>
                ))}
              </div>
            )}
            {brief.harmony.lock && (
              <p className="muted small">
                {progressions.find((p) => p.id === brief.harmony.progression)?.label}. The model only follows chord names loosely: the Harmony Check on each take says whether it stayed {mode}.
              </p>
            )}
          </Field>
        )}
      </section>

      <section>
        <Head title="Drums and bass" info={HELP.drums} />
        <Field label="Backbeat" info={HELP.backbeat}>
          <Seg value={brief.backbeat} options={o.backbeat} onChange={(backbeat) => set({ backbeat })} />
        </Field>
        <Field label="Hi-hats" info={HELP.hats} hint="Pick one or two">
          <Chips value={brief.hats} options={o.hats} onToggle={toggleHat} />
        </Field>
        <Field label="808" info={HELP.bass808} hint="The biggest single trap and drill identifier">
          <Chips value={brief.bass808} options={o.bass808} onToggle={toggleBass} />
        </Field>
      </section>

      {!locked && (
      <section>
        <Head title="Instruments" info={HELP.instruments} />
        <p className="muted">
          Up to {meta.max_instruments}. Tap ★ on a picked instrument to make it the lead melody.
        </p>
        {meta.instrument_groups.map((group) => (
          <div key={group} className="group">
            <div className="group-name">{group}</div>
            <div className="chips">
              {meta.instruments
                .filter((i) => i.group === group)
                .map((i) => {
                  const picked = brief.instruments.includes(i.id);
                  return (
                    <span key={i.id} className={`inst ${picked ? "on" : ""}`}>
                      <button
                        type="button"
                        aria-pressed={picked}
                        disabled={!picked && full}
                        onClick={() => toggleInstrument(i.id)}
                      >
                        {i.label}
                      </button>
                      {picked && (
                        <button
                          type="button"
                          className={`star ${brief.lead === i.id ? "lead" : ""}`}
                          aria-label={`Make ${i.label} the lead`}
                          aria-pressed={brief.lead === i.id}
                          onClick={() => set({ lead: i.id })}
                        >
                          {brief.lead === i.id ? "★" : "☆"}
                        </button>
                      )}
                    </span>
                  );
                })}
            </div>
          </div>
        ))}
      </section>
      )}

      <section>
        <Head title="Loop and takes" info={HELP.loopTakes} />
        <div className="row">
          <Field label="Loop length" info={HELP.loopBars}>
            <Seg
              value={brief.loop_bars}
              options={[2, 4, 8].map((n) => ({ id: n, label: `${n} bars` }))}
              onChange={(loop_bars) => set({ loop_bars })}
            />
          </Field>
          <Field label="Takes per run" info={HELP.takes}>
            <Seg
              value={brief.takes}
              options={[1, 2, 3, 4].map((n) => ({ id: n, label: String(n) }))}
              onChange={(takes) => set({ takes })}
            />
          </Field>
          <Field label="Seed" info={HELP.seed}>
            <input
              type="number"
              min={0}
              value={brief.seed}
              onChange={(e) => set({ seed: Math.max(0, Math.floor(Number(e.target.value) || 0)) })}
            />
          </Field>
        </div>
        <Field label="Extra notes" info={HELP.notes} hint="Optional. Words that pull toward kids' or game music are removed">
          <textarea
            rows={2}
            maxLength={300}
            value={brief.notes}
            placeholder="e.g. lots of reverb on the lead"
            onChange={(e) => set({ notes: e.target.value })}
          />
        </Field>
      </section>

      <section>
        <Head title="Vocals" info={HELP.vocals} />
        {!meta.vocals.available && <p className="hint warn">{meta.vocals.why}</p>}
        <Field label="Layers" info={HELP.vocalLayers} hint="Choose none for an instrumental. The words and the plan per section are in the Arrange step">
          <Chips
            value={brief.vocals.layers}
            options={meta.vocals.layers}
            onToggle={(id) => {
              const has = brief.vocals.layers.includes(id);
              const layers = has ? brief.vocals.layers.filter((l) => l !== id) : [...brief.vocals.layers, id];
              set({ vocals: { ...brief.vocals, layers: meta.vocals.layers.map((l) => l.id).filter((l) => layers.includes(l)) } });
            }}
          />
        </Field>
        {brief.vocals.layers.length > 0 && (
          <Field label="Voice" info={HELP.voice} hint="One voice for the whole song">
            <Chips
              value={[brief.vocals.voice || meta.vocals.default_voice]}
              options={meta.vocals.voices}
              onToggle={(id) => set({ vocals: { ...brief.vocals, voice: id } })}
            />
            <input
              type="text"
              aria-label="Voice, in your own words"
              placeholder="Or describe the voice in your own words"
              maxLength={200}
              value={meta.vocals.voices.some((v) => v.id === brief.vocals.voice) ? "" : brief.vocals.voice}
              onChange={(e) => set({ vocals: { ...brief.vocals, voice: e.target.value } })}
            />
          </Field>
        )}
      </section>

      <section>
        <Head title="Engine" info={HELP.engineSection} />
        <Field
          label="Make song engine"
          info={HELP.makeEngine}
          hint="Sketches and every edit always run on ACE-Step. MiniMax only drafts whole songs"
        >
          <Seg
            value={brief.engine}
            options={[
              { id: "acestep", label: "ACE-Step 1.5" },
              {
                id: "minimax",
                label: "MiniMax Music 3",
                disabled: locked || !meta.minimax.ready,
                title: locked ? "Sample mode builds with ACE-Step only" : meta.minimax.why || undefined,
              },
            ]}
            onChange={(engine) => set({ engine })}
          />
        </Field>
        {!meta.minimax.ready && <p className="hint">MiniMax is off: {meta.minimax.why}.</p>}
        {minimax && brief.vocals.layers.length > 0 && !meta.minimax.can_split_vocals && (
          <p className="hint warn">
            A draft with vocals is split with the ACE-Step base model, which is not set up. Clear the lead lyrics for an instrumental draft.
          </p>
        )}
        {minimax && (
          <p className="muted small">
            A draft opens as Drums, Music, Lead and Ad-libs lanes. Its length and tempo follow MiniMax, so the app fits it to your arrangement and says what it had to trim or stretch.
          </p>
        )}
      </section>
    </div>
  );
}
