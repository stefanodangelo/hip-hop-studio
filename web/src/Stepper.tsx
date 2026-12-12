import { Info } from "./controls";
import { HELP } from "./help";

export type StepState = "done" | "now" | "next" | "locked";

const NAMES = ["Brief", "Takes", "Arrange", "Edit", "Export"];

/** Where the song is. A step opens when the one before it has something to build on. */
export default function Stepper({ states, onGo }: { states: StepState[]; onGo: (i: number) => void }) {
  return (
    <nav className="stepper" aria-label="Progress">
      {NAMES.map((n, i) => (
        <button
          key={n}
          type="button"
          className={`step-chip ${states[i]}`}
          disabled={states[i] === "locked"}
          aria-current={states[i] === "now" ? "step" : undefined}
          onClick={() => onGo(i)}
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
