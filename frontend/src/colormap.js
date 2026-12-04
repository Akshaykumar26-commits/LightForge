// blue (low) to red (high), through cyan, green and yellow
const STOPS = [
  [0.19, 0.29, 0.78],
  [0.12, 0.67, 0.88],
  [0.25, 0.8, 0.4],
  [0.96, 0.85, 0.2],
  [0.86, 0.18, 0.12],
];

/** RGB (0..1) for t in 0..1; values outside are clamped. */
export function colormap(t) {
  const x = Math.min(1, Math.max(0, t)) * (STOPS.length - 1);
  const i = Math.min(Math.floor(x), STOPS.length - 2);
  const f = x - i;
  return STOPS[i].map((c, k) => c + (STOPS[i + 1][k] - c) * f);
}

export const GRADIENT_CSS = `linear-gradient(to right, ${STOPS.map(
  (c, i) => `rgb(${c.map((v) => Math.round(v * 255)).join(",")}) ${(i / (STOPS.length - 1)) * 100}%`,
).join(", ")})`;
