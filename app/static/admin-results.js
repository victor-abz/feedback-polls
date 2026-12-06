// Results tab: one chart per slide, moderation (hide words and text answers), CSV download and
// resets. Refreshes every 5 s while the tab is visible; charts update in place.
import { h, icon, pickText, createChart, chartKey, responsesText } from "./charts.js";
import { api, attempt, toast, confirmDialog } from "./admin-api.js";
import { typeLabel } from "./editor.js";

const REFRESH_MS = 5000;

export function mountResults(root, { pres, meta, onChange }) {
  const langs = pres.languages && pres.languages.length ? pres.languages : ["en", "rw"];
  const cards = new Map();
  let timer = 0;
  let inflight = false;
  let stopped = false;
  let loaded = false;
  let again = false;
  let closed = pres.status === "closed";

  const updated = h("span", { class: "rs-updated", "aria-live": "off" });
  const refreshBtn = h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => load(true) }, "Refresh");
  const csv = h("a", { class: "btn btn-sm btn-outline", "data-testid": "csv-link",
    href: `/admin/presentations/${pres.id}/responses.csv`, download: `responses-${pres.code}.csv` }, icon("download"), "Download CSV");
  const resetAll = h("button", { type: "button", class: "btn btn-sm btn-ghost text-error", onclick: resetEverything }, "Reset all responses");
  const list = h("div", { class: "rs-list" });
  const empty = h("div", { class: "ed-empty", hidden: true }, h("p", { class: "ed-empty-t" }, "No slides yet"),
    h("p", {}, "Add slides on the Slides tab. Their results appear here as answers come in."));
  const loading = h("p", { class: "rs-loading" }, "Loading results…");
  root.replaceChildren(h("div", { class: "rs" },
    h("div", { class: "ed-bar rs-bar" }, h("h2", { class: "ed-h" }, "Results"), updated,
      h("div", { class: "rs-actions" }, refreshBtn, csv, resetAll)),
    loading, empty, list));

  function schedule() {
    clearTimeout(timer);
    if (!stopped) timer = setTimeout(() => load(false), REFRESH_MS);
  }

  async function load(manual) {
    if (stopped) return;
    if (inflight) { again = true; return; }
    if (!manual && document.hidden) { schedule(); return; }
    inflight = true;
    refreshBtn.disabled = true;
    try {
      const data = await api(`/presentations/${pres.id}/results`);
      if (stopped) return;
      if (data && data.status) closed = data.status === "closed";
      render((data && data.slides) || []);
      loaded = true;
      updated.textContent = `Updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
      updated.classList.remove("is-stale");
    } catch (err) {
      if (!loaded) loading.textContent = err.message;
      else { updated.textContent = "Could not refresh. Trying again…"; updated.classList.add("is-stale"); }
      if (manual) toast(err.message, { error: true });
    } finally {
      inflight = false;
      refreshBtn.disabled = false;
      if (again && !stopped) { again = false; load(false); } else schedule();
    }
  }

  function render(slides) {
    loading.hidden = true;
    empty.hidden = slides.length > 0;
    const keep = new Set(slides.map((s) => s.id));
    cards.forEach((c, id) => { if (!keep.has(id)) { c.el.remove(); cards.delete(id); } });
    slides.forEach((s, i) => {
      let c = cards.get(s.id);
      if (!c || c.key !== chartKey(s)) {
        if (c) c.el.remove();
        c = makeCard(s);
        cards.set(s.id, c);
      }
      if (list.children[i] !== c.el) list.insertBefore(c.el, list.children[i] || null);
      c.update(s, i);
    });
  }

  function makeCard(slide) {
    const c = { key: chartKey(slide), slide };
    const ctx = {
      langs, showHidden: true, showTime: true, maxWords: 80, maxItems: 500,
      onWord: slide.type === "word_cloud" ? (word) => setWord(c, word, true) : null,
      onHide: slide.type === "open_text" ? (item) => setAnswer(item, !item.hidden) : null,
    };
    const num = h("span", { class: "rs-num" });
    const q = h("h3", { class: "rs-q" });
    const alt = h("p", { class: "rs-alt" });
    const count = h("span", { class: "rs-count" });
    const voting = h("span", { class: "rs-voting" });
    const reset = h("button", { type: "button", class: "btn btn-ghost btn-xs text-error", onclick: () => resetSlide(c) }, "Reset slide");
    const hint = h("p", { class: "rs-hint" });
    const hiddenBox = h("div", { class: "rs-hidden", hidden: true });
    c.chart = createChart(slide, ctx);
    c.el = h("section", { class: "rs-card", "aria-label": "Slide results" },
      h("header", { class: "rs-head" }, num,
        h("div", { class: "rs-titles" }, h("p", { class: "rs-type" }, typeLabel(slide.type, meta)), q, alt),
        h("div", { class: "rs-meta" }, count, voting, reset)),
      hint, h("div", { class: "rs-chart", "data-type": slide.type }, c.chart.el), hiddenBox);
    if (slide.type === "word_cloud") hint.textContent = "Click a word to hide it from the screen.";
    if (slide.type === "open_text") hint.textContent = "Hidden answers stay in the CSV and are shown faded here.";
    hint.hidden = !hint.textContent;

    c.update = (s, i) => {
      c.slide = s;
      c.index = i;
      num.textContent = String(i + 1);
      const t = pickText(s.text || {}, langs);
      q.textContent = t.text || "Untitled question";
      alt.textContent = t.alt || "";
      alt.hidden = !t.alt;
      if (t.lang) q.lang = t.lang;
      if (t.altLang) alt.lang = t.altLang;
      c.el.setAttribute("aria-label", `Slide ${i + 1} results`);
      const n = s.results && Number.isFinite(s.results.n) ? s.results.n : s.responses || 0;
      count.textContent = responsesText(n);
      // a closed presentation takes no answers, whatever the slide's own voting switch says
      const open = !closed && s.voting_open !== false;
      voting.textContent = closed ? "Presentation closed" : open ? "Voting open" : "Voting closed";
      voting.classList.toggle("is-closed", !open);
      reset.disabled = !n && !(s.responses > 0);
      c.chart.update(s.results || {}, s);
      if (s.type === "word_cloud") renderHidden(c, hiddenBox, (s.results && s.results.hidden) || (s.settings && s.settings.hidden_words) || []);
    };
    return c;
  }

  function renderHidden(c, box, words) {
    box.hidden = !words.length;
    if (!words.length) { box.replaceChildren(); return; }
    box.replaceChildren(
      h("p", { class: "rs-hk" }, `Hidden from the screen (${words.length})`),
      h("ul", { class: "rs-chips" }, words.map((word) => h("li", {},
        h("button", { type: "button", class: "rs-chip", title: "Show this word again", "aria-label": `Show “${word}” again`,
          onclick: () => setWord(c, word, false) }, h("span", { class: "rs-chip-t" }, word), icon("close"))))));
  }

  async function setWord(c, word, hidden) {
    const out = await attempt(() => api(`/slides/${c.slide.id}/hidden-words`, { method: "POST", body: { word, hidden } }));
    if (out === undefined) return;
    toast(hidden ? `“${word}” hidden` : `“${word}” shown again`, hidden
      ? { action: { label: "Undo", run: () => setWord(c, word, false) } } : {});
    load(true);
  }

  async function setAnswer(item, hidden) {
    const out = await attempt(() => api(`/responses/${item.id}/hide`, { method: "POST", body: { hidden } }));
    if (out === undefined) return;
    toast(hidden ? "Answer hidden from the screen" : "Answer shown again", hidden
      ? { action: { label: "Undo", run: () => setAnswer(item, false) } } : {});
    load(true);
  }

  async function resetSlide(c) {
    const s = c.slide;
    const n = s.results && Number.isFinite(s.results.n) ? s.results.n : s.responses || 0;
    const ok = await confirmDialog({
      title: `Reset slide ${c.index + 1}?`,
      body: `This deletes its ${responsesText(n)}. People can answer again. This cannot be undone.`,
      ok: "Reset slide", danger: true,
    });
    if (!ok) return;
    if ((await attempt(() => api(`/slides/${s.id}/reset`, { method: "POST" }), "Slide reset")) === undefined) return;
    load(true);
    if (onChange) onChange();
  }

  async function resetEverything() {
    const ok = await confirmDialog({
      title: "Reset all responses?",
      body: "Every answer on every slide is deleted and the presentation goes back to the lobby. Slides stay. This cannot be undone.",
      ok: "Reset all", danger: true,
    });
    if (!ok) return;
    if ((await attempt(() => api(`/presentations/${pres.id}/reset`, { method: "POST" }), "All responses deleted")) === undefined) return;
    load(true);
    if (onChange) onChange();
  }

  const onVisible = () => { if (!document.hidden && loaded) load(false); };
  document.addEventListener("visibilitychange", onVisible);
  load(true);

  return {
    stop() {
      stopped = true;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    },
  };
}
