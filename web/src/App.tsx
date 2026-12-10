import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import BriefForm from "./BriefForm";
import TakeCard from "./TakeCard";
import type { Brief, Meta, Preview, ProjectSummary, Song, Take } from "./types";

type SaveState = "saved" | "saving" | "error";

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
  const [creating, setCreating] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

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
        setSave("saved");
        setMenuOpen(false);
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
  const active = takes.some((t) => t.status === "queued" || t.status === "running");
  useEffect(() => {
    if (!active || !song) return;
    const id = song.id;
    const t = window.setInterval(() => {
      api
        .get(id)
        .then((s) => {
          setTakes(s.takes);
          if (!s.takes.some((x) => x.status === "queued" || x.status === "running")) {
            refreshList();
            api.meta().then(setMeta).catch(() => undefined);
          }
        })
        .catch(fail);
    }, 1500);
    return () => window.clearInterval(t);
  }, [active, song, fail, refreshList]);

  const generate = async () => {
    if (!song || !brief) return;
    setError(null);
    try {
      await flush();
      const s = await api.generate(song.id, brief.takes);
      setTakes(s.takes);
      document.getElementById("takes")?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      fail(e);
    }
  };

  const createSong = async (subgenre: string) => {
    try {
      await flush();
      const label = meta?.subgenres.find((s) => s.id === subgenre)?.label ?? "Beat";
      const s = await api.create(`${label} beat`, subgenre);
      await refreshList();
      await open(s.id);
      setCreating(false);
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
    () => [...takes].reverse().filter((t) => !(hideDiscarded && t.rating === "discard")),
    [takes, hideDiscarded],
  );

  if (!meta) {
    return (
      <main className="center">
        {error ? <p className="error">Cannot reach the backend: {error}</p> : <p>Loading…</p>}
        {error && <p className="muted">Start it with <code>hhs serve</code>.</p>}
      </main>
    );
  }

  const engine = meta.engine;

  return (
    <div className="app">
      <header className="top">
        <button type="button" className="menu" onClick={() => setMenuOpen(!menuOpen)} aria-label="Songs">
          ☰
        </button>
        <h1>HipHop Studio</h1>
        <span className="muted release">{meta.release} · beat sketchpad</span>
        <span className="spacer" />
        <span className={`chip ${engine.ready ? "ok" : ""}`} title="The engine starts when you make a beat">
          {engine.ready ? "● Engine running" : "○ Engine starts on demand"}
        </span>
        {engine.started_by_app && (
          <button type="button" className="link" onClick={() => api.engineStop().then((e) => setMeta({ ...meta, engine: e }))}>
            Free GPU
          </button>
        )}
      </header>

      <aside className={`side ${menuOpen ? "open" : ""}`}>
        <button type="button" className="primary wide" onClick={() => setCreating(!creating)}>
          + New beat
        </button>
        {creating && (
          <div className="chips newpick">
            {meta.subgenres.map((s) => (
              <button key={s.id} type="button" onClick={() => void createSong(s.id)}>
                {s.label}
              </button>
            ))}
          </div>
        )}
        <ul>
          {projects.map((p) => (
            <li key={p.id}>
              <button
                type="button"
                className={song?.id === p.id ? "on" : ""}
                onClick={() => void flush().then(() => open(p.id), () => undefined)}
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
            <button type="button" className="primary" onClick={() => setCreating(true)}>
              + New beat
            </button>
          </div>
        ) : (
          <div className="cols">
            <div className="left">
              <div className="title">
                <h2>{song.title}</h2>
                <button type="button" className="link" onClick={rename}>
                  Rename
                </button>
                <button type="button" className="link danger" onClick={remove}>
                  Delete
                </button>
                <span className={`save ${save}`}>
                  {save === "saved" ? "Saved" : save === "saving" ? "Saving…" : "Not saved"}
                </span>
              </div>
              <BriefForm brief={brief} meta={meta} onChange={edit} />
            </div>

            <div className="right">
              <div className="make">
                <button type="button" className="primary big" onClick={() => void generate()} disabled={active}>
                  {active ? "Making takes…" : `Make ${brief.takes} take${brief.takes > 1 ? "s" : ""}`}
                </button>
                <p className="muted small">
                  {preview
                    ? `${preview.key} · ${preview.bpm} BPM · ${meta.sketch_bars} bars (${Math.round(preview.duration_s)} s). The first take starts the engine, which can take a minute.`
                    : ""}
                </p>
              </div>

              {preview && (
                <details className="preview">
                  <summary>What the AI will hear</summary>
                  <p className="caption">{preview.caption}</p>
                  {preview.removed.length > 0 && (
                    <p className="check drift">Removed from your notes: {preview.removed.join(", ")}</p>
                  )}
                </details>
              )}

              <div className="takes-head" id="takes">
                <h3>Takes</h3>
                <label className="muted small">
                  <input type="checkbox" checked={hideDiscarded} onChange={(e) => setHideDiscarded(e.target.checked)} /> Hide
                  discarded
                </label>
              </div>
              {shown.length === 0 && <p className="muted">No takes yet. Press “Make” to hear the first ones.</p>}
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
          </div>
        )}
      </main>
    </div>
  );
}
