// Copies the Geist variable fonts and their licence from node_modules into app/static/fonts,
// so the app serves them itself (the CSP allows no font CDN).
import { copyFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const pkg = join(root, "node_modules", "geist");
const out = join(root, "app", "static", "fonts");
const files = [
  ["dist/fonts/geist-sans/Geist-Variable.woff2", "Geist-Variable.woff2"],
  ["dist/fonts/geist-mono/GeistMono-Variable.woff2", "GeistMono-Variable.woff2"],
  ["LICENSE.txt", "LICENSE.txt"],
];

mkdirSync(out, { recursive: true });
for (const [from, to] of files) copyFileSync(join(pkg, from), join(out, to));
console.log(`Copied ${files.length} font files to app/static/fonts`);
