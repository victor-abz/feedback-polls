// Per-presentation accent colour with readable text on top of it (WCAG 4.5:1).
// Sets the app's --accent* variables and the daisyUI primary colour for the current theme.
// The accent is '' (use the theme's own colours) or '#rrggbb'.
const HEX = /^#?([0-9a-f]{6})$/i;
function rgb(value) {
  const n = parseInt(HEX.exec(value)[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
const lin = (c) => { const s = c / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
const lum = ([r, g, b]) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
export const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
const hex = (c) => `#${c.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;
const mix = (a, b, w) => a.map((v, i) => v * (1 - w) + b[i] * w);
// Move colour towards `to` in small steps until it reaches `ratio` against `bg`.
const until = (colour, to, bg, ratio) => {
  let c = colour;
  for (let i = 0; i < 24 && contrast(c, bg) < ratio; i += 1) c = mix(c, to, 0.12);
  return c;
};

export function applyAccent(value) {
  if (!HEX.test(String(value || ""))) { resetAccent(); return; }
  const accent = rgb(String(value));
  const white = [255, 255, 255];
  const black = [0, 0, 0];
  const darkText = [11, 11, 13];
  const dark = /dark/.test(document.documentElement.dataset.theme || "");
  const bg = dark ? [11, 11, 13] : white;
  // Contrast is checked against the lightest (light theme) or brightest dark (dark theme) background
  // the colour sits on: the grey page (base-200), not only the white cards.
  const page = dark ? [21, 21, 24] : [246, 246, 247];
  const towards = dark ? white : black;
  // Filled controls and focus rings need 3:1 against the page; text in the accent colour needs more.
  const primary = until(accent, towards, page, dark ? 4.5 : 3);
  const onPrimary = contrast(primary, white) >= 4.5 ? white : darkText;
  const ink = until(accent, towards, page, 6);
  const root = document.documentElement.style;
  root.setProperty("--accent", hex(primary));
  root.setProperty("--on-accent", hex(onPrimary));
  root.setProperty("--accent-soft", hex(mix(primary, bg, dark ? 0.85 : 0.92)));
  root.setProperty("--accent-ink", hex(ink));
  root.setProperty("--color-primary", hex(primary));
  root.setProperty("--color-primary-content", hex(onPrimary));
  // The browser bar follows the page background; a page can opt in to the accent with data-accent.
  const meta = document.querySelector('meta[name="theme-color"][data-accent]');
  if (meta) meta.setAttribute("content", hex(primary));
}

const PROPS = ["--accent", "--on-accent", "--accent-soft", "--accent-ink", "--color-primary", "--color-primary-content"];
// Back to the theme's own colours: no accent set, or a page that shows no single presentation.
export function resetAccent() {
  const root = document.documentElement.style;
  PROPS.forEach((p) => root.removeProperty(p));
}
