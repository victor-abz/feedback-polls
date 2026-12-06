// Shared DOM helpers and live result charts for the presenter screen and the admin results tab.
// A chart is { el, update(results, slide) }. update() changes the existing nodes in place (widths,
// heights, counts, order) instead of rebuilding them, so CSS transitions run and nothing flickers
// between polls. Text from the server or from anonymous people only ever goes in as text nodes.

const SVG_NS = "http://www.w3.org/2000/svg";

export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  let value;
  Object.entries(attrs || {}).forEach(([key, v]) => {
    if (v === false || v == null) return;
    if (key === "class") el.className = v;
    else if (key === "value") value = v;
    else if (key.startsWith("on") && typeof v === "function") el.addEventListener(key.slice(2), v);
    else el.setAttribute(key, v === true ? "" : String(v));
  });
  kids.flat(Infinity).forEach((kid) => {
    if (kid == null || kid === false || kid === "") return;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  });
  // Set after the children exist, so a <select> can pick one of its options.
  if (value !== undefined) el.value = value;
  return el;
}

const PATHS = {
  prev: ["M15 18l-6-6 6-6"],
  next: ["M9 18l6-6-6-6"],
  up: ["M18 15l-6-6-6 6"],
  down: ["M6 9l6 6 6-6"],
  arrowUp: ["M12 19V5", "M6 11l6-6 6 6"],
  arrowDown: ["M12 5v14", "M6 13l6 6 6-6"],
  back: ["M15 18l-6-6 6-6"],
  plus: ["M12 5v14", "M5 12h14"],
  close: ["M18 6L6 18", "M6 6l12 12"],
  trash: ["M4 7h16", "M10 11v6", "M14 11v6", "M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12", "M9 7V4h6v3"],
  eye: ["M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z", "M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z"],
  eyeOff: ["M3 3l18 18", "M10.6 5.1A10 10 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3.2 4.1",
    "M6.6 6.6A17 17 0 0 0 2 12s3.5 7 10 7a9.7 9.7 0 0 0 5.4-1.6", "M9.9 9.9a3 3 0 0 0 4.2 4.2"],
  external: ["M14 4h6v6", "M20 4l-9 9", "M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"],
  copy: ["M9 9h11v11H9z", "M5 15H4V4h11v1"],
  download: ["M12 4v11", "M7 10l5 5 5-5", "M5 20h14"],
  check: ["M5 12.5l4.5 4.5L19 7.5"],
  choice: ["M4 6h10", "M4 12h16", "M4 18h7"],
  multi: ["M4 7l2 2 3-3.5", "M12 7.5h8", "M4 15l2 2 3-3.5", "M12 15.5h8"],
  cloud: ["M7 18a4.5 4.5 0 0 1-.7-8.95A6 6 0 0 1 17.8 9.5 4.25 4.25 0 0 1 17 18z"],
  text: ["M20 15a2 2 0 0 1-2 2H8l-4 4V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z", "M8 9h8", "M8 12.5h5"],
  likert: ["M3 12h18", "M5 9v6", "M9.5 9v6", "M14.5 9v6", "M19 9v6"],
  star: ["M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"],
  scale: ["M4 20v-6", "M9 20V8", "M14 20V4", "M19 20v-9"],
  lock: ["M6 11h12v9H6z", "M8.5 11V8a3.5 3.5 0 0 1 7 0v3"],
  unlock: ["M6 11h12v9H6z", "M8.5 11V8a3.5 3.5 0 0 1 6.8-1.2"],
  home: ["M4 11l8-7 8 7", "M6 9.5V20h12V9.5"],
  qr: ["M4 4h6v6H4z", "M14 4h6v6h-6z", "M4 14h6v6H4z", "M14 14h2v2h-2z", "M18 18h2v2h-2z", "M18 14h2", "M14 19h2"],
  expand: ["M4 9V4h5", "M20 9V4h-5", "M4 15v5h5", "M20 15v5h-5"],
  shrink: ["M9 4v5H4", "M15 4v5h5", "M9 20v-5H4", "M15 20v-5h5"],
  grip: ["M9 6h.01", "M15 6h.01", "M9 12h.01", "M15 12h.01", "M9 18h.01", "M15 18h.01"],
  more: ["M5 12h.01", "M12 12h.01", "M19 12h.01"],
};

export function icon(name, cls = "ico") {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.setAttribute("class", cls);
  (PATHS[name] || []).forEach((d) => {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.append(path);
  });
  return svg;
}

// Slide text in the presentation's languages: `main` in the first language that has text, `alt`
// in the second presentation language when it has different text.
export function pickText(obj, langs) {
  const order = langs && langs.length ? langs : ["en", "rw"];
  const all = [...order, ...["en", "rw"].filter((l) => !order.includes(l))];
  const get = (lang) => String((obj && obj[lang]) || "").trim();
  const mainLang = all.find((lang) => get(lang)) || order[0];
  const altLang = order.find((lang) => lang !== mainLang && get(lang) && get(lang) !== get(mainLang));
  return { text: get(mainLang), lang: mainLang, alt: altLang ? get(altLang) : "", altLang: altLang || "" };
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
export const responsesText = (n) => plural(n || 0, "response", "responses");
const pct = (n, total) => (total ? Math.round((100 * n) / total) : 0);
// The server rounds the average once (half-up, one decimal); toFixed(1) only pads 4 to "4.0".
const mean = (x) => (x == null ? "–" : Number(x).toFixed(1));
const WAITING = "Waiting for the first answers…";
const LIKERT = ["Strongly disagree", "Disagree", "Neutral", "Agree", "Strongly agree"];

function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

// New marks grow from zero: they are created at 0, one style flush, then the target is set.
function settle(pending) {
  if (!pending.length) return;
  void pending[0][0].offsetWidth;
  pending.forEach(([el, prop, v]) => el.style.setProperty(prop, v));
}

function labelNodes(label) {
  return [h("span", { lang: label.lang || null }, label.text || "–"),
    label.alt ? h("small", { class: "ch-alt", lang: label.altLang || null }, label.alt) : null].filter(Boolean);
}

// Horizontal bars keyed by `key`, in the given order. Only the leading count takes the accent.
function barList() {
  const el = h("div", { class: "ch-bars", role: "list" });
  const rows = new Map();
  return {
    el,
    set(items, total) {
      const max = Math.max(0, ...items.map((it) => it.count));
      const keep = new Set(items.map((it) => it.key));
      rows.forEach((r, key) => { if (!keep.has(key)) { r.row.remove(); rows.delete(key); } });
      const grow = [];
      items.forEach((it, i) => {
        let r = rows.get(it.key);
        if (!r) {
          r = { lbl: h("div", { class: "ch-lbl" }), fill: h("div", { class: "ch-fill" }), num: h("b"), pct: h("small"), sig: "" };
          r.row = h("div", { class: "ch-row", role: "listitem" }, r.lbl, h("div", { class: "ch-track" }, r.fill),
            h("div", { class: "ch-val" }, r.num, r.pct));
          r.fill.style.setProperty("width", "0%");
          r.fresh = true;
          rows.set(it.key, r);
        }
        if (el.children[i] !== r.row) el.insertBefore(r.row, el.children[i] || null);
        const sig = `${it.label.text}\u0000${it.label.alt || ""}`;
        if (r.sig !== sig) {
          r.sig = sig;
          r.lbl.replaceChildren(...labelNodes(it.label));
          r.lbl.title = [it.label.text, it.label.alt].filter(Boolean).join(" / ");
        }
        const width = max ? `${Math.max(it.count ? 0.75 : 0, (100 * it.count) / max)}%` : "0%";
        if (r.fresh) { grow.push([r.fill, "width", width]); r.fresh = false; } else r.fill.style.setProperty("width", width);
        setText(r.num, String(it.count));
        setText(r.pct, total ? `${pct(it.count, total)}%` : "");
        r.row.classList.toggle("is-lead", it.count > 0 && it.count === max);
      });
      el.classList.toggle("is-many", items.length > 6);
      el.classList.toggle("is-crowded", items.length > 9);
      settle(grow);
    },
  };
}

function hero(caption) {
  const value = h("b", { class: "ch-big" });
  const sub = h("span", { class: "ch-sub" });
  const extra = h("span", { class: "ch-extra" });
  const el = h("div", { class: "ch-hero" }, value, extra, h("span", { class: "ch-cap" }, caption), sub);
  return { el, value, sub, extra };
}

function choiceChart(slide, ctx) {
  const bars = barList();
  const el = h("div", { class: "chart ch-choice" }, bars.el);
  return {
    el,
    update(res) {
      const options = (res && res.options) || [];
      bars.set(options.map((o) => ({ key: o.id, label: pickText(o, ctx.langs), count: o.count || 0 })), (res && res.n) || 0);
    },
  };
}

function likertChart(slide, ctx) {
  const top = hero("agree or strongly agree");
  const bars = barList();
  const el = h("div", { class: "chart ch-split ch-likert" }, top.el, bars.el);
  return {
    el,
    update(res) {
      const n = (res && res.n) || 0;
      const counts = (res && res.counts) || [];
      setText(top.value, n && res.agree_pct != null ? `${Math.round(res.agree_pct)}%` : "–");
      setText(top.sub, `Average ${mean(res && res.mean)} / 5`);
      bars.set([4, 3, 2, 1, 0].map((i) => ({ key: i, label: { text: LIKERT[i] }, count: counts[i] || 0 })), n);
    },
  };
}

function starChart(slide, ctx) {
  const top = hero("out of 5");
  const on = h("span", { class: "ch-stars-on" }, "★★★★★");
  top.extra.append(h("span", { class: "ch-stars", "aria-hidden": "true" }, "★★★★★", on));
  on.style.setProperty("width", "0%");
  let fresh = true;
  const bars = barList();
  const el = h("div", { class: "chart ch-split ch-star" }, top.el, bars.el);
  return {
    el,
    update(res) {
      const n = (res && res.n) || 0;
      const counts = (res && res.counts) || [];
      const avg = res && res.mean != null ? Number(res.mean) : null;
      setText(top.value, mean(avg));
      setText(top.sub, responsesText(n));
      const width = `${avg == null ? 0 : Math.min(100, (100 * avg) / 5)}%`;
      if (fresh) { settle([[on, "width", width]]); fresh = false; } else on.style.setProperty("width", width);
      bars.set([5, 4, 3, 2, 1].map((s) => ({ key: s, label: { text: `${s} ★` }, count: counts[s - 1] || 0 })), n);
    },
  };
}

function scaleChart(slide, ctx) {
  const top = hero("average out of 10");
  const plot = h("div", { class: "ch-cols" });
  const axis = h("div", { class: "ch-axis", "aria-hidden": "true" });
  const cols = [];
  for (let i = 0; i <= 10; i += 1) {
    const num = h("span", { class: "ch-n" });
    const stick = h("span", { class: "ch-stick" });
    const col = h("div", { class: "ch-col", role: "listitem" }, h("span", { class: "sr-only" }, `${i}: `), num, stick);
    col.style.setProperty("--h", "0");
    plot.append(col);
    axis.append(h("span", {}, String(i)));
    cols.push({ col, num });
  }
  plot.setAttribute("role", "list");
  const low = h("span", { class: "ch-end" });
  const high = h("span", { class: "ch-end" });
  const ends = h("div", { class: "ch-ends" }, low, high);
  const el = h("div", { class: "chart ch-split ch-scale" }, top.el, h("div", { class: "ch-plot" }, plot, axis, ends));
  let fresh = true;
  return {
    el,
    update(res, current) {
      const counts = (res && res.counts) || [];
      const n = (res && res.n) || 0;
      const max = Math.max(0, ...counts.slice(0, 11));
      setText(top.value, mean(res && res.mean));
      setText(top.sub, responsesText(n));
      const grow = [];
      cols.forEach((c, i) => {
        const v = counts[i] || 0;
        const height = String(max ? (100 * v) / max : 0);
        if (fresh) grow.push([c.col, "--h", height]); else c.col.style.setProperty("--h", height);
        setText(c.num, v ? String(v) : "");
        c.col.classList.toggle("is-lead", v > 0 && v === max);
      });
      fresh = false;
      settle(grow);
      const settings = ((current || slide) && (current || slide).settings) || {};
      const lo = pickText(settings.low_label, ctx.langs).text;
      const hi = pickText(settings.high_label, ctx.langs).text;
      setText(low, lo ? `0 = ${lo}` : "");
      setText(high, hi ? `10 = ${hi}` : "");
      ends.hidden = !lo && !hi;
    },
  };
}

// Stable pseudo-random order: a word keeps its place while its count grows.
function hash(text) {
  let x = 2166136261;
  for (let i = 0; i < text.length; i += 1) { x ^= text.charCodeAt(i); x = Math.imul(x, 16777619); }
  return x >>> 0;
}

function cloudChart(slide, ctx) {
  const box = h("div", { class: "ch-cloud" });
  const empty = h("p", { class: "ch-empty" }, WAITING);
  const el = h("div", { class: "chart ch-cloudwrap" }, box, empty);
  const words = new Map();
  if (ctx.onWord) box.classList.add("is-mod");
  return {
    el,
    update(res) {
      const list = ((res && res.words) || []).slice(0, ctx.maxWords || 80);
      empty.hidden = list.length > 0;
      box.hidden = !list.length;
      const counts = list.map((w) => w.count || 0);
      const max = Math.max(0, ...counts);
      const min = Math.min(max, ...counts);
      // A tie at the top has no leader, unless only one word has come in.
      const lead = list.length && (max > min || list.length === 1) ? list[0].text : null;
      box.style.setProperty("--ws", String(Math.max(0.5, Math.min(1, 1 - (list.length - 6) / 90))));
      const keep = new Set(list.map((w) => w.text));
      words.forEach((node, text) => { if (!keep.has(text)) { node.remove(); words.delete(text); } });
      const grow = [];
      list.slice().sort((a, b) => hash(a.text) - hash(b.text) || (a.text < b.text ? -1 : 1)).forEach((w, i) => {
        let node = words.get(w.text);
        if (!node) {
          node = ctx.onWord
            ? h("button", { type: "button", class: "ch-w", "data-testid": "word", onclick: () => ctx.onWord(w.text, node) }, w.text)
            : h("span", { class: "ch-w", "data-testid": "word" }, w.text);
          node.style.setProperty("--w", "0");
          node.dataset.fresh = "1";
          words.set(w.text, node);
        }
        if (box.children[i] !== node) box.insertBefore(node, box.children[i] || null);
        const weight = max === min ? (list.length <= 3 ? 0.85 : 0.35) : Math.sqrt(((w.count || 0) - min) / (max - min));
        const value = weight.toFixed(3);
        if (node.dataset.fresh) { delete node.dataset.fresh; grow.push([node, "--w", value]); } else node.style.setProperty("--w", value);
        node.classList.toggle("is-lead", w.text === lead);
        node.title = ctx.onWord ? `${plural(w.count || 0, "time", "times")}. Click to hide this word.` : plural(w.count || 0, "time", "times");
      });
      settle(grow);
    },
  };
}

const clock = (iso) => {
  if (!iso) return "";
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
};

function wallChart(slide, ctx) {
  const box = h("div", { class: "ch-wall" });
  const empty = h("p", { class: "ch-empty" }, WAITING);
  const el = h("div", { class: "chart ch-wallwrap" }, box, empty);
  const cards = new Map();
  let first = true;
  return {
    el,
    update(res) {
      const all = (res && res.items) || [];
      const list = all.filter((it) => ctx.showHidden || !it.hidden).slice(0, ctx.maxItems || 500);
      empty.hidden = list.length > 0;
      box.hidden = !list.length;
      const keep = new Set(list.map((it) => it.id));
      cards.forEach((c, id) => { if (!keep.has(id)) { c.card.remove(); cards.delete(id); } });
      list.forEach((it, i) => {
        let c = cards.get(it.id);
        if (!c) {
          c = { txt: h("p", { class: "ch-ctext" }), meta: h("span", { class: "ch-cmeta" }) };
          c.card = h("article", { class: "ch-card", "data-testid": "text-card" }, c.txt);
          if (ctx.showTime || ctx.showHidden) c.card.append(h("div", { class: "ch-cfoot" }, c.meta));
          if (ctx.onHide) {
            c.btnLabel = h("span", { class: "ch-hide-l" });
            c.btnIcon = h("span", { class: "ch-hide-i" });
            c.btn = h("button", { type: "button", class: "ch-hide", "data-testid": "text-hide",
              onclick: () => ctx.onHide(c.item, c.card) }, c.btnIcon, c.btnLabel);
            c.card.append(c.btn);
          }
          if (!first) {
            c.card.classList.add("is-new");
            c.card.addEventListener("animationend", () => c.card.classList.remove("is-new"), { once: true });
          }
          cards.set(it.id, c);
        }
        c.item = it;
        if (box.children[i] !== c.card) box.insertBefore(c.card, box.children[i] || null);
        setText(c.txt, it.text || "");
        c.card.classList.toggle("is-hidden", !!it.hidden);
        setText(c.meta, [ctx.showHidden && it.hidden ? "Hidden from the screen" : "", ctx.showTime ? clock(it.at) : ""]
          .filter(Boolean).join(" · "));
        if (c.btn) {
          const label = it.hidden ? "Show" : "Hide";
          if (c.btnLabel.textContent !== label) {
            c.btnLabel.textContent = label;
            c.btnIcon.replaceChildren(icon(it.hidden ? "eye" : "eyeOff"));
            c.btn.setAttribute("aria-label", it.hidden ? "Show this answer on the screen" : "Hide this answer from the screen");
          }
        }
      });
      first = false;
    },
  };
}

function unknownChart(slide) {
  const el = h("div", { class: "chart" }, h("p", { class: "ch-empty" }, `No chart for slide type ${slide.type}.`));
  return { el, update() {} };
}

const BUILDERS = {
  single_choice: choiceChart, multiple_choice: choiceChart, likert: likertChart, star_rating: starChart,
  scale_10: scaleChart, word_cloud: cloudChart, open_text: wallChart,
};

// ctx: { langs, onWord(text, node), onHide(item, card), showHidden, showTime, maxWords, maxItems }.
// ctx is read on every update, so a caller can change ctx.langs without rebuilding the chart.
// Attach chart.el to the page before the first update() so new marks grow from zero.
export function createChart(slide, ctx = {}) {
  const make = BUILDERS[slide.type] || unknownChart;
  const chart = make(slide, ctx);
  chart.key = chartKey(slide);
  return chart;
}

export const chartKey = (slide) => `${slide.id}:${slide.type}`;
