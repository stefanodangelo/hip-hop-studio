/** Seconds from the start of a song take to the start of a 1-based bar. A take with a beat switch
 *  carries a tempo map of [first bar, BPM]; without one the whole song is at `bpm`. Mirrors
 *  tempomap.py on the backend. */
export function barStartS(map: [number, number][] | null | undefined, bpm: number, bar: number): number {
  const changes = map && map.length ? map : [[1, bpm] as [number, number]];
  let seconds = 0;
  for (let i = 0; i < changes.length; i++) {
    const [first, tempo] = changes[i];
    const next = i + 1 < changes.length ? changes[i + 1][0] : Infinity;
    if (bar <= first) break;
    seconds += (Math.min(next, bar) - first) * (240 / tempo);
  }
  return seconds;
}

/** The 1-based bar (fractional) a playback position falls in. */
export function barAtS(map: [number, number][] | null | undefined, bpm: number, seconds: number): number {
  const changes = map && map.length ? map : [[1, bpm] as [number, number]];
  let bar = 1;
  let left = seconds;
  for (let i = 0; i < changes.length; i++) {
    const [first, tempo] = changes[i];
    const next = i + 1 < changes.length ? changes[i + 1][0] : Infinity;
    const barS = 240 / tempo;
    const span = (next - first) * barS;
    if (left < span || next === Infinity) return first + left / barS;
    left -= span;
    bar = next;
  }
  return bar;
}
