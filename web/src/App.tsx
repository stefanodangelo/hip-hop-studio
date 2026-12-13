import { barAtS } from "./tempo";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import ArrangeView from "./ArrangeView";
import BriefForm from "./BriefForm";
import { Field, Head, Info } from "./controls";
import { HELP } from "./help";
import { ImportGrid, ImportPick } from "./ImportSong";
import Studio from "./Studio";
import SampleTab from "./SampleTab";
import Stepper, { type StepState } from "./Stepper";
import Help from "./guide/Help";
import { Icon } from "./daw";
import { VocalsSwitch } from "./StudioVocals";
import TakeCard from "./TakeCard";
import type { Arrangement, Asset, Brief, Meta, Preview, ProjectSummary, Song, Take } from "./types";

type SaveState = "saved" | "saving" | "error";

/** Each step of the strip is a screen of its own. Brief is the side pane, not a screen. */
type View = "takes" | "arrange" | "edit" | "export";
const VIEWS: (View | null)[] = [null, "takes", "arrange", "edit", "export"];

/** A short fingerprint of the events, so the player reloads the mix when they change. */
function versionOf(a: Arrangement): string {
  const text = JSON.stringify([a.events, a.levels]);
  let h = 0;
  for (let i = 0; i < text.length; i++) h = (h * 31 + text.charCodeAt(i)) | 0;
  return (h >>> 0).toString(36);
}

const isBusy = (t: Take) => t.status === "queued" || t.status === "running" || t.status === "processing";

export default function App() {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [song, setSong] = useState<Song | null>(null);
  const [brief, setBrief] = useState<Brief | null>(null);
  const [takes, setTakes] = useState<Take[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [save, setSave] = useState<SaveState>("saved");
  const [error, setError] = useState<string | null>(null);
  const [hideDiscarded, setHideDiscarded] = useState(true);
  const [pane, setPane] = useState<null | "pick" | "brief" | "import">(null);
  // the uploaded file whose grid is being checked, in the import pane
  const [importing, setImporting] = useState<{ id: string; file: string } | null>(null);
  const [menuOpen, setMenuOpen] = useState(false); // the song library drawer
  const [arr, setArr] = useState<Arrangement | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [savedVersion, setSavedVersion] = useState("0");
  const [playhead, setPlayhead] = useState<number | null>(null);
  const [view, setView] = useState<View>("takes");
  const [exportId, setExportId] = useState<string | null>(null);

  const arrDirty = useRef(false);
  const latestArr = useRef<{ id: string; arr: Arrangement } | null>(null);
  const arrTimer = useRef<number | undefined>(undefined);
  const dirty = useRef(false);
  const latest = useRef<{ id: string; brief: Brief } | null>(null);
  const timer = useRef<number | undefined>(undefined);

  const fail = useCallback((e: unknown) => setError(e instanceof Error ? e.message : String(e)), []);
  const refreshList = useCallback(() => api.list().then(setProjects).catch(fail), [fail]);

  useEffect(() => {
    api.meta().then(setMeta).catch(fail);
    refreshList();
  }, [fail, refreshList]);

  const open = useCallback(
    async (id: string) => {
      try {
        const s = await api.get(id);
        setSong(s);
        setBrief(s.brief);
        setTakes(s.takes);
        setArr(s.arrangement);
        setSavedVersion(versionOf(s.arrangement));
        setPlayhead(null);
        const started = s.brief.sample.mode !== "none" || s.takes.some((t) => t.status === "ok");
        const imported = s.source === "import" && s.takes.some((t) => t.kind === "song" && t.status === "ok");
        setView(imported ? "edit" : started ? "arrange" : "takes");
        window.scrollTo({ top: 0 });
        api.assets(id).then(setAssets, () => setAssets([]));
        arrDirty.current = false;
        setSave("saved");
        if (window.innerWidth < 900) setMenuOpen(false);
        localStorage.setItem("hhs.last", id);
      } catch (e) {
        fail(e);
      }
    },
    [fail],
  );

  // reopen the last song once the list is known
  useEffect(() => {
    if (song || projects.length === 0) return;
    const last = localStorage.getItem("hhs.last");
    open(projects.find((p) => p.id === last)?.id ?? projects[0].id);
  }, [projects, song, open]);

  // autosave the brief shortly after the last edit
  const flush = useCallback(async () => {
    window.clearTimeout(timer.current);
    const pending = latest.current;
    if (!dirty.current || !pending) return;
    dirty.current = false;
    setSave("saving");
    try {
      await api.saveBrief(pending.id, pending.brief);
      setSave(dirty.current ? "saving" : "saved");
    } catch (e) {
      dirty.current = true;
      setSave("error");
      fail(e);
      throw e;
    }
  }, [fail]);

  const flushArr = useCallback(async () => {
    window.clearTimeout(arrTimer.current);
    const pending = latestArr.current;
    if (!arrDirty.current || !pending) return;
    arrDirty.current = false;
    setSave("saving");
    try {
      const s = await api.saveArrangement(pending.id, pending.arr);
      setSavedVersion(versionOf(s.arrangement));
      setSave(arrDirty.current || dirty.current ? "saving" : "saved");
    } catch (e) {
      arrDirty.current = true;
      setSave("error");
      fail(e);
      throw e;
    }
  }, [fail]);

  const editArr = (next: Arrangement) => {
    if (!song) return;
    setArr(next);
    latestArr.current = { id: song.id, arr: next };
    arrDirty.current = true;
    setSave("saving");
    window.clearTimeout(arrTimer.current);
    arrTimer.current = window.setTimeout(() => void flushArr().catch(() => undefined), 600);
  };

  const upload = async (file: File, kind: Asset["kind"] = "tag") => {
    if (!song) return undefined;
    try {
      const made = await api.uploadAsset(song.id, file, kind);
      setAssets(await api.assets(song.id));
      return made;
    } catch (e) {
      fail(e);
      return undefined;
    }
  };

  const makeVocals = async (takeId: string, count: number) => {
    if (!song) return;
    setError(null);
    try {
      await Promise.all([flush(), flushArr()]);
      const s = await api.makeVocals(song.id, takeId, { count });
      setTakes(s.takes);
    } catch (e) {
      fail(e);
    }
  };

  const edit = (next: Brief) => {
    if (!song) return;
    setBrief(next);
    latest.current = { id: song.id, brief: next };
    dirty.current = true;
    setSave("saving");
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void flush().catch(() => undefined), 700);
  };

  // show what the engine will be told
  useEffect(() => {
    if (!brief) return;
    const t = window.setTimeout(() => {
      api.preview(brief).then(setPreview).catch(() => setPreview(null));
    }, 300);
    return () => window.clearTimeout(t);
  }, [brief]);

  // poll while takes are being made
  const active = takes.some(isBusy);
  useEffect(() => {
    if (!active || !song) return;
    const id = song.id;
    const t = window.setInterval(() => {
      api
        .get(id)
        .then((s) => {
          setTakes(s.takes);
          if (!s.takes.some(isBusy)) {
            refreshList();
            api.meta().then(setMeta).catch(() => undefined);
          }
        })
        .catch(fail);
    }, 1500);
    return () => window.clearInterval(t);
  }, [active, song, fail, refreshList]);

  // an import that finishes brings a tempo, sections and a vocal plan with it: open the song afresh,
  // which lands on Edit
  const importStatus = [...takes].reverse().find((t) => t.engine === "import")?.status;
  const awaited = useRef<string | null>(null);
  useEffect(() => {
    if (!song) return;
    if (importStatus === "processing") awaited.current = song.id;
    else if (importStatus === "ok" && awaited.current === song.id) {
      awaited.current = null;
      void open(song.id);
    }
  }, [importStatus, song, open]);

  const generate = async () => {
    if (!song || !brief) return;
    setError(null);
    try {
      await flush();
      const s = await api.generate(song.id, brief.takes);
      setTakes(s.takes);
      setPane(null);
      setView("takes");
    } catch (e) {
      fail(e);
    }
  };

  const generateSong = async () => {
    if (!song || !brief) return;
    setError(null);
    try {
      await Promise.all([flush(), flushArr()]);
      const s = await api.generateSong(song.id, brief.takes);
      setTakes(s.takes);
    } catch (e) {
      fail(e);
    }
  };

  const createSong = async (subgenre: string) => {
    try {
      await Promise.all([flush(), flushArr()]);
      const label = meta?.subgenres.find((s) => s.id === subgenre)?.label ?? "Beat";
      const s = await api.create(`${label} beat`, subgenre);
      await refreshList();
      await open(s.id);
      setPane("brief");
    } catch (e) {
      fail(e);
    }
  };

  const mutate = (p: Promise<Song>) =>
    p.then((s) => {
      setTakes(s.takes);
      refreshList();
    }, fail);

  const rename = async () => {
    if (!song) return;
    const title = window.prompt("Song name", song.title)?.trim();
    if (!title) return;
    try {
      const s = await api.rename(song.id, title);
      setSong({ ...song, title: s.title });
      refreshList();
    } catch (e) {
      fail(e);
    }
  };

  const remove = async () => {
    if (!song || !window.confirm(`Delete "${song.title}"? It moves to data/trash.`)) return;
    try {
      await api.remove(song.id);
      setSong(null);
      setBrief(null);
      setTakes([]);
      localStorage.removeItem("hhs.last");
      await refreshList();
    } catch (e) {
      fail(e);
    }
  };

  const shown = useMemo(
    () => [...takes].reverse().filter((t) => t.kind !== "song" && !(hideDiscarded && t.rating === "discard")),
    [takes, hideDiscarded],
  );
  // Studio edits apply in place: a song shows as its newest finished edit, and edits still being
  // made (or that failed) show in the Studio only
  const songTakes = useMemo(() => {
    const replaced = new Set(takes.filter((t) => t.parent && t.status === "ok" && t.rating !== "discard").map((t) => t.parent));
    return [...takes]
      .reverse()
      .filter((t) => t.kind === "song" && !(hideDiscarded && t.rating === "discard"))
      .filter((t) => !replaced.has(t.id) && (!t.parent || t.status === "ok"));
  }, [takes, hideDiscarded]);
  const layoutKey = (a: { kind: string; bars: number }[]) => a.map((s) => `${s.kind}:${s.bars}`).join(",");
  const isStale = (t: Take) =>
    !!arr && !!t.structure && layoutKey(t.structure) !== layoutKey(arr.sections);

  if (!meta) {
    return (
      <main className="center">
        {error ? <p className="error">Cannot reach the backend: {error}</p> : <p>Loading…</p>}
        {error && <p className="muted">Start it with <code>hhs serve</code>.</p>}
      </main>
    );
  }

  const engine = meta.engine;
  const sampleMode = !!brief && brief.sample.mode !== "none";
  const hasSketch = takes.some((t) => t.kind !== "song" && t.status === "ok");
  const hasSong = takes.some((t) => t.kind === "song" && t.status === "ok");
  const takesDone = hasSketch || hasSong || sampleMode;
  const imported = song?.source === "import";
  const importBusy = importStatus === "processing";
  const importError = [...takes].reverse().find((t) => t.engine === "import" && t.status === "failed")?.error;
  const states: StepState[] = [
    "done",
    takesDone ? "done" : "next",
    hasSong ? "done" : "next",
    hasSong ? "next" : "locked",
    hasSong ? "next" : "locked",
  ];
  const firstNext = states.indexOf("next");
  if (firstNext >= 0) states[firstNext] = "now";
  // Edit and Export need a finished song take; before that they show Arrange
  const shownView: View = (view === "edit" || view === "export") && !hasSong ? "arrange" : view;
  const show = (v: View) => {
    setView(v);
    window.scrollTo({ top: 0 });
  };
  const goStep = (i: number) => {
    const v = VIEWS[i];
    if (v) show(v);
    else setPane("brief");
  };
  const next = (v: View, text: string) => (
    <div className="next-step">
      <button type="button" className="primary" onClick={() => show(v)}>
        {text} →
      </button>
    </div>
  );

  const closePane = () => setPane(null);
  const openNew = () => {
    setMenuOpen(false);
    setImporting(null);
    void Promise.all([flush(), flushArr()]).then(() => setPane("pick"), () => undefined);
  };

  // what the help guide is told about where the person is
  const SCREEN_LABELS: Record<string, string> = { takes: "Takes", arrange: "Arrange", edit: "Edit", export: "Export" };
  const PANE_LABELS = { pick: "New beat", brief: "Brief", import: "Import a song" } as const;
  const guideScreen = song
    ? pane
      ? { id: `pane.${pane}`, label: PANE_LABELS[pane] }
      : { id: shownView, label: SCREEN_LABELS[shownView] }
    : { id: pane ? `pane.${pane}` : "home", label: pane ? PANE_LABELS[pane] : "Home" };
  const guideFacts = song
    ? [
        `A beat is open: ${song.title}.`,
        hasSong ? "A full song take exists." : takesDone ? "Sketch takes exist, but no full song yet." : "No takes yet.",
      ]
    : ["No beat is open."];

  const brand = (
    <div className="brand">
      <span className="logo" aria-hidden>
        <Icon name="wave" size={15} />
      </span>
      <h1>HipHop Studio</h1>
    </div>
  );
  const header = (
    <header className="top">
      <button type="button" className="menu" onClick={() => setMenuOpen(!menuOpen)} aria-label="Songs">
        ☰
      </button>
      {brand}
      {song && (
        <div className="title">
          <h2>{song.title}</h2>
          {brief && <span className="muted small">{meta.subgenres.find((g) => g.id === brief.subgenre)?.label ?? ""} · {brief.bpm} BPM{preview ? ` · ${preview.key}` : ""}</span>}
          <button type="button" className="link" onClick={rename}>
            Rename
          </button>
          <button type="button" className="link danger" onClick={remove}>
            Delete
          </button>
          <span className={`save ${save}`}>{save === "saved" ? "Saved" : save === "saving" ? "Saving…" : "Not saved"}</span>
        </div>
      )}
      <span className="spacer" />
      {song && brief && <Stepper states={states} current={VIEWS.indexOf(shownView)} onGo={goStep} />}
      <span className="spacer" />
      <Help screen={guideScreen} facts={guideFacts} floating={pane !== null} />
      <span className={`chip ${engine.ready ? "ok" : ""}`} title="The engine starts when you make a beat">
        {engine.ready ? "● Engine running" : "○ Engine starts on demand"}
      </span>
      <Info about="the engine" text={HELP.engine} />
      {engine.started_by_app && (
        <button type="button" className="link" onClick={() => api.engineStop().then((e) => setMeta({ ...meta, engine: e }))}>
          Free GPU
        </button>
      )}
    </header>
  );

  const rail = (
    <nav className="rail" aria-label="Library">
      <button type="button" className={menuOpen ? "on" : ""} aria-pressed={menuOpen} onClick={() => setMenuOpen(!menuOpen)} title="Your beats">
        <Icon name="songs" size={18} />
        <span>Songs</span>
      </button>
      <button type="button" onClick={openNew} title="New beat">
        <Icon name="plus" size={18} />
        <span>New</span>
      </button>
      <button
        type="button"
        title="Import a song"
        onClick={() => {
          setImporting(null);
          setPane("import");
        }}
      >
        <Icon name="upload" size={18} />
        <span>Import</span>
      </button>
    </nav>
  );

  const sidebar = (
    <aside className={`side ${menuOpen || !song ? "open" : ""}`} aria-label="Your beats">
      <button type="button" className="primary wide" onClick={openNew}>
        + New beat
      </button>
      <div className="head">
        <span className="muted small">Your beats</span>
        <Info about="the song list" text={HELP.songs} />
      </div>
      <ul>
        {projects.map((p) => (
          <li key={p.id}>
            <button
              type="button"
              className={song?.id === p.id ? "on" : ""}
              onClick={() => void Promise.all([flush(), flushArr()]).then(() => open(p.id), () => undefined)}
            >
              <span>{p.title}</span>
              <span className="muted small">
                {p.takes_ok} takes{p.kept ? ` · ${p.kept} kept` : ""}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {projects.length === 0 && <p className="muted">No songs yet. Start with “New beat”.</p>}
    </aside>
  );
  const newBeatPane = pane && (
    <>
      <div className="scrim" onClick={closePane} aria-hidden />
      <aside
        className="pane"
        role="dialog"
        aria-label="New beat"
        onKeyDown={(e) => {
          if (e.key === "Escape") closePane();
        }}
      >
        <div className="pane-head">
          <div className="head">
            <h2>{pane === "pick" ? "New beat" : pane === "import" ? "Import a song" : `Brief: ${song?.title ?? ""}`}</h2>
            <Info about="this pane" text={HELP.pane} />
          </div>
          <button type="button" className="link" onClick={closePane} aria-label="Close">
            ✕
          </button>
        </div>
        <div className="pane-body">
          {pane === "import" ? (
            importing ? (
              <ImportGrid
                key={importing.file}
                meta={meta}
                songId={importing.id}
                file={importing.file}
                onStarted={(s) => {
                  setTakes(s.takes);
                  setImporting(null);
                  closePane();
                  show("takes");
                }}
                onError={fail}
              />
            ) : (
              <ImportPick
                meta={meta}
                onCreated={async (s, file) => {
                  await refreshList();
                  await open(s.id);
                  setImporting({ id: s.id, file });
                }}
                onError={fail}
              />
            )
          ) : pane === "pick" || !song || !brief ? (
            <>
              <p className="muted">Pick a subgenre to start. Everything else has a sensible default and can be changed next.</p>
              <div className="chips newpick">
                {meta.subgenres.map((g) => (
                  <button key={g.id} type="button" onClick={() => void createSong(g.id)}>
                    {g.label}
                  </button>
                ))}
              </div>
              <p className="muted">Already have the song? Start from the audio and go straight to Edit.</p>
              <button
                type="button"
                onClick={() => {
                  setImporting(null);
                  setPane("import");
                }}
              >
                Import a song
              </button>
            </>
          ) : (
            <>
              <BriefForm brief={brief} meta={meta} onChange={edit} />
              {meta.features.sample && !imported && (
                <details className="pane-sample" open={sampleMode}>
                  <summary>Build around a sample (optional)</summary>
                  <SampleTab
                    songId={song.id}
                    meta={meta}
                    onBrief={(b) => {
                      setBrief(b);
                      latest.current = { id: song.id, brief: b };
                    }}
                    onUpload={async (f) => void (await upload(f, "sample"))}
                    onError={fail}
                  />
                </details>
              )}
              {preview && (
                <details className="preview">
                  <summary>What the AI will hear</summary>
                  <p className="caption">{HELP.preview}</p>
                  <p className="caption">{preview.caption}</p>
                  {preview.removed.length > 0 && <p className="check drift">Removed from your notes: {preview.removed.join(", ")}</p>}
                </details>
              )}
            </>
          )}
        </div>
        {pane === "brief" && imported && (
          <div className="pane-foot">
            <p className="muted small">This song was imported. The brief only words the new parts the engine makes in it.</p>
          </div>
        )}
        {pane === "brief" && song && brief && !imported && (
          <div className="pane-foot">
            {sampleMode ? (
              <button
                type="button"
                className="primary big"
                onClick={() => {
                  void flush().catch(() => undefined);
                  closePane();
                  show("arrange");
                }}
              >
                Go to Arrange
              </button>
            ) : (
              <button type="button" className="primary big" onClick={() => void generate()} disabled={active}>
                {active ? "Making takes…" : `Make ${brief.takes} take${brief.takes > 1 ? "s" : ""}`}
              </button>
            )}
            <p className="muted small">
              {sampleMode
                ? "A sample builds whole songs, so there are no short takes first."
                : preview
                  ? `${preview.key} · ${preview.bpm} BPM · ${meta.sketch_bars} bars (${Math.round(preview.duration_s)} s). The first take starts the engine, which can take a minute.`
                  : ""}
            </p>
          </div>
        )}
      </aside>
    </>
  );

  const briefRows: [string, string][] = brief
    ? [
        ["Subgenre", meta.subgenres.find((g) => g.id === brief.subgenre)?.label ?? brief.subgenre],
        ["Tempo", `${brief.bpm} BPM · ${brief.feel}`],
        ["Key", preview?.key ?? (brief.key_root ? `${brief.key_root} ${brief.key_colour}` : brief.key_colour)],
        ["Instruments", brief.instruments.join(", ") || "none"],
        ["Vocals", brief.vocals.layers.join(", ") || "none"],
        ["Engine", brief.engine],
        ["Sample", brief.sample.mode === "none" ? "none" : brief.sample.mode],
        ["Takes", String(brief.takes)],
      ]
    : [];

  const takesView = song && brief && (
    <section className="stage takes" id="step-takes" aria-label="Takes">
      <div className="toolbar">
        <Head title="Takes" info={imported ? HELP.importSong : HELP.takeList} />
        {!sampleMode && !imported && (
          <button type="button" className="primary" onClick={() => void generate()} disabled={active}>
            {active ? "Making…" : hasSketch ? `Make ${brief.takes} more` : `Make ${brief.takes} take${brief.takes > 1 ? "s" : ""}`}
          </button>
        )}
        <button type="button" onClick={() => setPane("brief")}>
          Edit brief
        </button>
        <label className="muted small">
          <input type="checkbox" checked={hideDiscarded} onChange={(e) => setHideDiscarded(e.target.checked)} /> Hide discarded
        </label>
        <span className="spacer" />
        {imported ? hasSong && next("edit", "Next: Edit") : takesDone && next("arrange", "Next: Arrange")}
      </div>
      <div className="stage-body">
        <div className="lanes-list">
          {sampleMode && <p className="locked muted">A sample builds whole songs. Go straight to Arrange and press Make song.</p>}
          {imported && (
            <div className="panel">
              <p>
                Imported from <strong>{song.import_file}</strong>.
              </p>
              {importBusy && (
                <>
                  <p className="muted small">Fitting it to the grid and separating the vocals. A whole song can take a few minutes.</p>
                  <div className="bar" aria-hidden />
                </>
              )}
              {importError && !importBusy && !hasSong && <p className="error">{importError}</p>}
              {!importBusy && !hasSong && song.import_file && (
                <button
                  type="button"
                  className="primary"
                  onClick={() => {
                    setImporting({ id: song.id, file: song.import_file as string });
                    setPane("import");
                  }}
                >
                  Check the grid and import
                </button>
              )}
            </div>
          )}
          {!imported && !sampleMode && shown.length === 0 && <p className="locked muted">No takes yet. Press “Make” to hear the first ones.</p>}
          {shown.map((t) => (
            <TakeCard
              key={t.id}
              songId={song.id}
              take={t}
              formats={meta.export_formats}
              onRate={(r) => void mutate(api.rate(song.id, t.id, r))}
              onDelete={() => void mutate(api.deleteTake(song.id, t.id))}
            />
          ))}
        </div>
        <aside className="inspector" aria-label="Brief">
          <div className="insp-tabs">
            <span className="insp-title">Brief</span>
          </div>
          <div className="insp-body">
            <dl className="kv">
              {briefRows.map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
            <button type="button" onClick={() => setPane("brief")}>
              Edit brief
            </button>
            {preview && <p className="muted small">{preview.caption}</p>}
          </div>
        </aside>
      </div>
    </section>
  );

  const songList = song && brief && (
    <>
      <div className="takes-head">
        <Head title="Song takes" info={HELP.songTakeList} />
      </div>
      {songTakes.length === 0 && <p className="muted">No song takes yet. Set the sections, then press “Make song”.</p>}
      {songTakes.map((t) => (
        <TakeCard
          key={t.id}
          songId={song.id}
          take={t}
          version={savedVersion}
          stale={isStale(t)}
          onTime={(s) => setPlayhead(s === null ? null : barAtS(t.tempo_map, t.bpm ?? brief.bpm, s))}
          formats={meta.export_formats}
          downloads={false}
          onRate={(r) => void mutate(api.rate(song.id, t.id, r))}
          onDelete={() => void mutate(api.deleteTake(song.id, t.id))}
        />
      ))}
    </>
  );

  const arrangeView = song && brief && (
    <section className="stage-wrap" id="step-arrange" aria-label="Arrange">
      {importBusy ? (
        <p className="locked muted">The song is still being imported; its sections arrive when it is done.</p>
      ) : !arr ? (
        <p className="locked muted">Loading the arrangement…</p>
      ) : (
        <ArrangeView
          arrangement={arr}
          brief={brief}
          meta={meta}
          assets={assets}
          takes={takes}
          busy={active}
          playheadBar={playhead}
          onChange={editArr}
          onUpload={async (f) => void (await upload(f, "tag"))}
          onMakeVocals={(id, n) => void makeVocals(id, n)}
          makeButton={
            <button type="button" className="primary" onClick={() => void generateSong()} disabled={active} title="Builds the full song from the brief and these sections, locked to the bar grid">
              {active ? "Making…" : `Make song (${brief.takes} take${brief.takes > 1 ? "s" : ""})`}
            </button>
          }
          songTakes={songList}
          next={hasSong && next("edit", "Next: Edit")}
        />
      )}
    </section>
  );

  const editView = song && brief && arr && (
    <section className="stage-wrap" id="step-edit" aria-label="Edit">
      {!meta.features.studio ? (
        <p className="locked muted">The Studio is turned off on this server.</p>
      ) : (
        <Studio
          songId={song.id}
          meta={meta}
          takes={takes}
          arrangement={arr}
          bpm={brief.bpm}
          version={savedVersion}
          busy={active}
          assets={assets}
          keyName={preview?.key}
          onGoArrange={() => show("arrange")}
          onUpload={(f) => upload(f, "song")}
          imported={imported}
          onSong={setTakes}
          onArrangement={editArr}
          onRate={(id, r) => void mutate(api.rate(song.id, id, r))}
          onDelete={(id) => void mutate(api.deleteTake(song.id, id))}
          onError={fail}
        />
      )}
    </section>
  );

  const chosenExport = songTakes.find((t) => t.id === exportId) ?? songTakes[0];
  const exportView = song && (
    <section className="stage export" id="step-export" aria-label="Export">
      <div className="export-card">
        <div className="row-head">
          <Head title="Export" info={HELP.export} />
        </div>
        <p className="muted small">Each song as it is now, with every edit. Download the mix in any format, or the stems as a zip.</p>
        {songTakes.length > 1 && (
          <Field label="Song take" info={HELP.songTakeList}>
            <select aria-label="Song take to export" value={chosenExport?.id ?? ""} onChange={(e) => setExportId(e.target.value)}>
              {songTakes.map((t) => (
                <option key={t.id} value={t.id}>
                  Song take {t.number}
                  {t.edit ? ` · last edit ${t.edit.label}` : ""}
                  {t.rating === "keep" ? " · kept" : ""}
                </option>
              ))}
            </select>
          </Field>
        )}
        {chosenExport && (
          <>
            <div className="export-vox">
              <span>Vocals</span>
              <VocalsSwitch songId={song.id} base={chosenExport} working={active} onSong={setTakes} onError={fail} />
              <span className="muted small">
                {(chosenExport.muted ?? []).some((x) => ["lead", "adlibs", "vocalisms"].includes(x)) ? "Off: every file below is the instrumental." : "Switch off for the instrumental."}
              </span>
            </div>
            <TakeCard
              key={chosenExport.id}
              songId={song.id}
              take={chosenExport}
              version={savedVersion}
              stale={isStale(chosenExport)}
              formats={meta.export_formats}
              onRate={(r) => void mutate(api.rate(song.id, chosenExport.id, r))}
              onDelete={() => void mutate(api.deleteTake(song.id, chosenExport.id))}
            />
          </>
        )}
      </div>
    </section>
  );

  return (
    <div className={`app daw ${menuOpen || !song ? "lib-open" : ""}`}>
      {header}
      {rail}
      {sidebar}

      <main>
        {error && (
          <div className="banner" role="alert">
            <span>{error}</span>
            <button type="button" className="link" onClick={() => setError(null)}>
              Dismiss
            </button>
          </div>
        )}

        {!song || !brief ? (
          <div className="empty">
            <h2>Make a beat from a brief</h2>
            <p className="muted">Pick a subgenre, adjust what you care about, get up to four takes.</p>
            <button type="button" className="primary" onClick={openNew}>
              + New beat
            </button>
          </div>
        ) : (
          <>
            {shownView === "takes" && takesView}
            {shownView === "arrange" && arrangeView}
            {shownView === "edit" && editView}
            {shownView === "export" && exportView}
          </>
        )}
      </main>
      {newBeatPane}
    </div>
  );
}
