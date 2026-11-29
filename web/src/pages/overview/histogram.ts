export const BIN = 0.5;
export const SCORE_MIN = 1;
const SCORE_MAX = 7;

/** Raw scores into fixed-width bins; the last bin includes the maximum. */
export function histogram(ces: number[]): { from: number; count: number }[] {
  const bins = Math.round((SCORE_MAX - SCORE_MIN) / BIN);
  const counts = new Array<number>(bins).fill(0);
  for (const value of ces) {
    const index = Math.min(bins - 1, Math.max(0, Math.floor((value - SCORE_MIN) / BIN)));
    counts[index] = (counts[index] ?? 0) + 1;
  }
  return counts.map((count, index) => ({ from: SCORE_MIN + index * BIN, count }));
}
