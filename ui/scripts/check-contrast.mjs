// WCAG AA check for the design tokens in src/app.css: every text colour against the
// darkest patches of the silk background, and white or ink on every accent fill.
// Run with `npm run check:contrast`; exits non-zero when any pair is below 4.5:1.
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../src/app.css", import.meta.url), "utf8");
const token = (name) => {
  const match = css.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`));
  if (!match) throw new Error(`token --${name} not found in app.css`);
  return match[1];
};
const rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const over = (fg, alpha, bg) => fg.map((c, i) => Math.round(c * alpha + bg[i] * (1 - alpha)));
const luminance = (c) => {
  const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const ratio = (a, b) => { const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

// The silk background's stops and its two strongest blobs at their drawn opacity.
const silk = [
  rgb("#f0ead8"), rgb("#f7eff0"), rgb("#dadfff"),
  over(rgb("#e6a1d0"), 0.6, rgb("#f7eff0")), over(rgb("#a3afff"), 0.7, rgb("#dadfff")),
];
const textOnSilk = ["ink", "graphite", "santiago-ink", "sofia-ink", "danger-ink", "signal-ink"];
const onFill = [["#ffffff", "santiago"], ["#ffffff", "sofia"], ["#ffffff", "danger"], [token("ink"), "signal"], ["#ffffff", "ink"]];

let failures = 0;
const report = (label, value) => {
  const ok = value >= 4.5;
  if (!ok) failures += 1;
  console.log(`${ok ? "ok  " : "FAIL"} ${label.padEnd(34)} ${value.toFixed(2)}:1`);
};
for (const name of textOnSilk) report(`--${name} on silk (worst)`, Math.min(...silk.map((bg) => ratio(rgb(token(name)), bg))));
for (const [fg, fill] of onFill) report(`${fg} on --${fill}`, ratio(rgb(fg), rgb(token(fill))));
process.exit(failures ? 1 : 0);
