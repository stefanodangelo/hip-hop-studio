import { useEffect, useRef, useState, type ReactNode } from "react";
import { HELP } from "./help";
import { slug } from "./guide/anchors";
import type { Opt } from "./types";

// An info text is the key it is stored under in HELP, which makes a steady id for the help guide.
const HELP_KEYS = new Map<string, string>(Object.entries(HELP).map(([key, text]) => [text, key]));
const guideId = (info: string, label: string) => HELP_KEYS.get(info) ?? slug(label);
/** What the help guide may read off a labelled control. */
const guide = (label: string, info: string, kind?: string) => ({
  "data-guide-label": label,
  "data-guide-id": guideId(info, label),
  "data-guide-purpose": info.replace(/\n+/g, " "),
  ...(kind ? { "data-guide-kind": kind } : {}),
});

/** An "i" button that shows what a control does. It works by tap, so it also works on a phone. */
export function Info({ about, text }: { about: string; text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="info" aria-label={`About ${about}`} aria-expanded={open} onClick={() => setOpen(!open)}>
        i
      </button>
      {open && (
        <div className="info-text" role="note">
          {text.split("\n").map((p) => (
            <p key={p}>{p}</p>
          ))}
        </div>
      )}
    </>
  );
}

/** A panel heading with its info button. */
export function Head({ title, info, about = title }: { title: string; info: string; about?: string }) {
  return (
    <div className="head" {...guide(title, info, "region")}>
      <h3>{title}</h3>
      <Info about={about} text={info} />
    </div>
  );
}

export function Field({
  label,
  info,
  hint,
  children,
}: {
  label: string;
  info: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <div className="field" {...guide(label, info)}>
      <div className="field-label">
        <span>{label}</span>
        <Info about={label} text={info} />
        {hint && <span className="hint">{hint}</span>}
      </div>
      {children}
    </div>
  );
}

/** One choice out of a few, shown as buttons. */
export function Seg<T extends string | number>({
  value,
  options,
  onChange,
  disabled,
}: {
  value: T;
  options: { id: T; label: string; disabled?: boolean; title?: string }[];
  onChange: (v: T) => void;
  disabled?: boolean;
}) {
  return (
    <div className="seg" role="radiogroup">
      {options.map((o) => (
        <button
          key={String(o.id)}
          type="button"
          role="radio"
          aria-checked={o.id === value}
          className={o.id === value ? "on" : ""}
          disabled={disabled || o.disabled}
          title={o.title}
          onClick={() => onChange(o.id)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Several choices, with an optional maximum. */
export function Chips({
  value,
  options,
  onToggle,
  disabled,
}: {
  value: string[];
  options: Opt[];
  onToggle: (id: string) => void;
  disabled?: boolean;
}) {
  return (
    <div className="chips">
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          aria-pressed={value.includes(o.id)}
          className={value.includes(o.id) ? "on" : ""}
          disabled={disabled}
          onClick={() => onToggle(o.id)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** A popup that asks before something that cannot be taken back. Escape or the backdrop cancel. */
export function Confirm({
  title,
  children,
  yes,
  onYes,
  onNo,
}: {
  title: string;
  children: ReactNode;
  yes: string;
  onYes: () => void;
  onNo: () => void;
}) {
  const noRef = useRef<HTMLButtonElement>(null);
  useEffect(() => noRef.current?.focus(), []);
  return (
    <>
      <div className="scrim" onClick={onNo} aria-hidden />
      <div
        className="confirm"
        role="alertdialog"
        aria-modal="true"
        aria-label={title}
        onKeyDown={(e) => {
          if (e.key === "Escape") onNo();
          e.stopPropagation(); // keys here are for the popup, not the player behind it
        }}
      >
        <h3>{title}</h3>
        <div className="small">{children}</div>
        <div className="actions">
          <button type="button" className="danger" onClick={onYes}>
            {yes}
          </button>
          <button type="button" ref={noRef} onClick={onNo}>
            Cancel
          </button>
        </div>
      </div>
    </>
  );
}
