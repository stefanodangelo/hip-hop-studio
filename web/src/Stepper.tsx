import { Info } from "./controls";
import { HELP } from "./help";

export type StepState = "done" | "now" | "next" | "locked";

const NAMES = ["Brief", "Takes", "Arrange", "Edit", "Export"];

/** Where the song is. A step opens when the one before it has something to build on. */
export default function Stepper({
  states,
  current = null,
  onGo,
}: {
  states: StepState[];
  /** The step whose own screen is showing, if any (Edit has one). */
  current?: number | null;
  onGo: (i: number) => void;
}) {
  return (
    <nav className="stepper" aria-label="Progress">
      {NAMES.map((n, i) => (
        <button
          key={n}
          type="button"
          className={`step-chip ${states[i]} ${current === i ? "here" : ""}`}
          disabled={states[i] === "locked"}
          aria-current={current === i ? "page" : current === null && states[i] === "now" ? "step" : undefined}
          onClick={() => onGo(i)}
          data-guide-label={n}
          data-guide-id={`step.${n.toLowerCase()}`}
          data-guide-kind="nav"
          data-guide-value={current === i ? "current" : undefined}
          data-guide-why={states[i] === "locked" ? "Opens once there is a song take." : undefined}
        >
          <span className="step-mark" aria-hidden>
            {states[i] === "done" ? "✓" : states[i] === "locked" ? "–" : i + 1}
          </span>
          {n}
        </button>
      ))}
      <Info about="the progress strip" text={HELP.steps} />
    </nav>
  );
}
