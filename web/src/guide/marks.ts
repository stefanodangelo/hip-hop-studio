/**
 * The hand-drawn marks on top of the overlay: a loop round the thing to press, a box round a
 * panel, an arrow pointing in. They follow the element while it moves (scroll, resize, a panel
 * opening) and are drawn once per step, so they never change shape on their own.
 */
import type { Shape } from "./types";

const NS = "http://www.w3.org/2000/svg";

/** A small seeded random source, so the same step always looks the same. */
function seeded(text: string): () => number {
  let h = 2166136261;
  for (const ch of text) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return () => {
    h = Math.imul(h ^ (h >>> 15), 2246822507);
    h = Math.imul(h ^ (h >>> 13), 3266489909);
    return ((h ^= h >>> 16) >>> 0) / 4294967296;
  };
}

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

const fixed = (n: number) => n.toFixed(1);

/**
 * A closed loop round `box` that overshoots its start a little, like a pen. `power` 2 is an
 * ellipse; larger values square the corners off.
 */
export function loopPath(box: Box, pad: number, power: number, seed: string): string {
  const rnd = seeded(seed);
  const p1 = rnd() * 6.28;
  const p2 = rnd() * 6.28;
  const start = rnd() * 6.28;
  const cx = box.x + box.w / 2;
  const cy = box.y + box.h / 2;
  // an ellipse needs about 1/√2 of the box to just enclose its corners
  const k = power === 2 ? 0.62 : 0.52;
  const a = box.w * k + pad;
  const b = box.h * k + pad;
  const steps = 80;
  const turns = 1.1;
  const points: string[] = [];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const th = start + t * turns * Math.PI * 2;
    const wobble = 1 + 0.035 * Math.sin(2 * th + p1) + 0.025 * Math.sin(3 * th + p2) + 0.045 * t;
    const c = Math.cos(th);
    const s = Math.sin(th);
    const x = cx + a * wobble * Math.sign(c) * Math.abs(c) ** (2 / power);
    const y = cy + b * wobble * Math.sign(s) * Math.abs(s) ** (2 / power);
    points.push(`${i ? "L" : "M"}${fixed(x)} ${fixed(y)}`);
  }
  return points.join("");
}

const DIRECTIONS: [number, number][] = [
  [-1, -1],
  [0, -1],
  [-1, 0],
  [1, -1],
  [0, 1],
  [1, 0],
  [-1, 1],
  [1, 1],
].map(([x, y]) => {
  const n = Math.hypot(x, y);
  return [x / n, y / n];
});

const hits = (a: Box, b: Box) => a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;

/**
 * A curved arrow ending at the box. It starts on the side facing `toward` (the popover), if
 * there is room, and never runs under `avoid`.
 */
export function arrowPath(box: Box, avoid: Box | null, toward: Box | null, view: { w: number; h: number }): string | null {
  const cx = box.x + box.w / 2;
  const cy = box.y + box.h / 2;
  let order = DIRECTIONS;
  if (toward) {
    const dx = toward.x + toward.w / 2 - cx;
    const dy = toward.y + toward.h / 2 - cy;
    const n = Math.hypot(dx, dy) || 1;
    order = [...DIRECTIONS].sort((u, v) => v[0] * dx / n + v[1] * dy / n - (u[0] * dx / n + u[1] * dy / n));
  }
  for (const length of [110, 84, 60]) {
    for (const [ux, uy] of order) {
      // where the line meets the edge of the box, plus a gap
      const edge = Math.min(box.w / 2 / (Math.abs(ux) || 1e-6), box.h / 2 / (Math.abs(uy) || 1e-6));
      const hx = cx + ux * (edge + 12);
      const hy = cy + uy * (edge + 12);
      const tx = hx + ux * length;
      const ty = hy + uy * length;
      if (tx < 12 || ty < 12 || tx > view.w - 12 || ty > view.h - 12) continue;
      const span: Box = { x: Math.min(hx, tx) - 4, y: Math.min(hy, ty) - 4, w: Math.abs(tx - hx) + 8, h: Math.abs(ty - hy) + 8 };
      if (avoid && hits(span, avoid)) continue;
      // bend the shaft sideways a little, and put the head on the end of the bend
      const bend = length * 0.18;
      const qx = (hx + tx) / 2 - uy * bend;
      const qy = (hy + ty) / 2 + ux * bend;
      const ang = Math.atan2(hy - qy, hx - qx);
      const head = 13;
      const left = `${fixed(hx - head * Math.cos(ang - 0.5))} ${fixed(hy - head * Math.sin(ang - 0.5))}`;
      const right = `${fixed(hx - head * Math.cos(ang + 0.5))} ${fixed(hy - head * Math.sin(ang + 0.5))}`;
      return `M${fixed(tx)} ${fixed(ty)}Q${fixed(qx)} ${fixed(qy)} ${fixed(hx)} ${fixed(hy)}M${left}L${fixed(hx)} ${fixed(hy)}L${right}`;
    }
  }
  return null;
}

const rect = (r: DOMRect): Box => ({ x: r.x, y: r.y, w: r.width, h: r.height });

export class Marks {
  private svg: SVGSVGElement;
  private ring: SVGPathElement;
  private arrow: SVGPathElement;
  private raf = 0;
  private target: HTMLElement | null = null;
  private shape: Shape = "circle";
  private seed = "";
  private last = "";

  constructor() {
    this.svg = document.createElementNS(NS, "svg");
    this.svg.setAttribute("class", "guide-marks");
    this.svg.setAttribute("aria-hidden", "true");
    this.svg.setAttribute("data-guide-ignore", "");
    this.ring = document.createElementNS(NS, "path");
    this.arrow = document.createElementNS(NS, "path");
    for (const p of [this.ring, this.arrow]) {
      p.setAttribute("pathLength", "1");
      this.svg.appendChild(p);
    }
    document.body.appendChild(this.svg);
  }

  show(el: HTMLElement, shape: Shape, seed: string) {
    this.target = el;
    this.shape = shape;
    this.seed = seed;
    this.last = "";
    this.svg.classList.remove("draw");
    void this.svg.getBoundingClientRect(); // lets the drawing restart
    this.svg.classList.add("draw");
    cancelAnimationFrame(this.raf);
    this.tick();
  }

  /** Keep pointing at the same thing if the page replaced its element. Does not redraw. */
  follow(el: HTMLElement) {
    if (el === this.target) return;
    this.target = el;
    this.last = "";
  }

  hide() {
    cancelAnimationFrame(this.raf);
    this.target = null;
    this.ring.removeAttribute("d");
    this.arrow.removeAttribute("d");
  }

  destroy() {
    this.hide();
    this.svg.remove();
  }

  private tick = () => {
    const el = this.target;
    if (!el) return;
    if (!el.isConnected) {
      this.ring.removeAttribute("d");
      this.arrow.removeAttribute("d");
    } else {
      const box = rect(el.getBoundingClientRect());
      const pop = document.querySelector(".driver-popover");
      const popBox = pop ? rect(pop.getBoundingClientRect()) : null;
      const key = [box.x, box.y, box.w, box.h, popBox?.x, popBox?.y, popBox?.w, popBox?.h, innerWidth, innerHeight]
        .map((n) => Math.round(Number(n ?? 0)))
        .join(",");
      if (key !== this.last) {
        this.last = key;
        this.svg.setAttribute("viewBox", `0 0 ${innerWidth} ${innerHeight}`);
        // a loop round something long and thin (a slider, a wide field) would spill off the page
        const loop = this.shape === "circle" && box.w < 320 && box.w < box.h * 6;
        this.ring.setAttribute("d", loopPath(box, loop ? 8 : 4, loop ? 2 : 7, this.seed));
        const arrow =
          this.shape === "arrow"
            ? arrowPath(box, popBox && { x: popBox.x - 10, y: popBox.y - 10, w: popBox.w + 20, h: popBox.h + 20 }, popBox, {
                w: innerWidth,
                h: innerHeight,
              })
            : null;
        if (arrow) this.arrow.setAttribute("d", arrow);
        else this.arrow.removeAttribute("d");
      }
    }
    this.raf = requestAnimationFrame(this.tick);
  };
}
