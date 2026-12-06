// Presenter screen for a projector: the lobby (join code and QR), then one slide at a time with live
// results. Polls the live payload every 1.5 s; navigation sends a control request and applies its
// reply. Controls live in a reserved band at the bottom and fade out while the mouse is idle.
import { applyAccent } from "./accent.js";
import { api, apiRaw, attempt, toast, setToastHost, openDialog, hostOf } from "./admin-api.js";
import { h, icon, pickText, createChart, chartKey, responsesText } from "./charts.js";

const POLL_MS = 1500;
const HIDDEN_TAB_POLL_MS = 6000;
const IDLE_MS = 2500;
// "No longer exists" only after this many JSON not_found replies in a row; then the screen keeps
// checking slowly and comes back by itself if the presentation answers again.
const GONE_AFTER = 3;
const GONE_POLL_MS = 15000;

const code = (location.pathname.match(/^\/present\/(\d{6})\/?$/) || [])[1] || "";
const state = {
  pid: null, live: null, text: "", epoch: 0, busy: 0, queue: Promise.resolve(), intended: undefined,
  chart: null, timer: 0, failures: 0, inflight: false, again: false, accent: null, announced: undefined, gone: false, goneHits: 0,
  wantResults: undefined, wantVoting: undefined,
};
const ctx = { langs: ["en", "rw"], maxWords: 50, maxItems: 40, onWord: hideWord, onHide: hideAnswer };
const ui = {};

const setText = (el, text) => { if (el.textContent !== text) el.textContent = text; };
const ids = () => ((state.live && state.live.outline) || []).map((o) => o.id);
const currentId = () => (state.intended !== undefined ? state.intended
  : state.live ? (state.live.current_slide_id == null ? null : state.live.current_slide_id) : null);
const countOf = (slide) => {
  const n = slide && slide.results && slide.results.n;
  return typeof n === "number" ? n : (slide && slide.responses) || 0;
};

// ----- Shell -----
function ctlButton(testid, iconName, label, title, run, iconOnly = false) {
  const text = h("span", { class: iconOnly ? "sr-only" : "pv-blabel" }, label);
  const btn = h("button", { type: "button", class: "pv-btn", "data-testid": testid, title }, icon(iconName), text);
  // A mouse click leaves no focus behind, so Space keeps meaning "next slide".
  btn.addEventListener("click", (e) => { if (e.detail > 0) btn.blur(); run(); });
  btn.text = text;
  btn.dataset.icon = iconName;
  return btn;
}

function setIcon(btn, name) {
  if (btn.dataset.icon === name) return;
  btn.dataset.icon = name;
  btn.replaceChild(icon(name), btn.firstChild);
}

function buildShell() {
  ui.msg = h("div", { class: "pv-msg" }, h("p", {}, "Loading…"));

  ui.lobbyTitle = h("p", { class: "pv-ltitle" });
  ui.host = h("span", { class: "pv-host" });
  ui.code = h("span", { class: "pv-code", "data-testid": "join-code" });
  ui.joined = h("p", { class: "pv-joined", "data-testid": "joined-count" });
  ui.closed = h("p", { class: "pv-closed", hidden: true }, "Closed: answers are paused");
  ui.qr = h("img", { class: "pv-qrimg", "data-testid": "join-qr", alt: "", width: "600", height: "600", decoding: "async" });
  ui.lobby = h("section", { class: "pv-lobby", "data-testid": "present-lobby", hidden: true },
    ui.lobbyTitle,
    h("div", { class: "pv-lgrid" },
      h("div", { class: "pv-ljoin" },
        h("p", { class: "pv-lstep" }, "Scan the QR code or go to"),
        h("p", { class: "pv-addr" }, ui.host, h("wbr"), ui.code), ui.joined, ui.closed),
      h("div", { class: "pv-qrbox" }, ui.qr)));

  ui.q = h("h1", { class: "pv-qtext", "data-testid": "slide-question" });
  ui.qalt = h("p", { class: "pv-qalt", hidden: true });
  ui.results = h("div", { class: "pv-results", "data-testid": "results" });
  ui.hiddenCount = h("p", { class: "pv-hcount" });
  ui.resultsHidden = h("div", { class: "pv-rhidden", "data-testid": "results-hidden", hidden: true },
    icon("eyeOff", "pv-hico"), h("p", { class: "pv-htitle" }, "Results hidden"), ui.hiddenCount);
  ui.slide = h("section", { class: "pv-slide", hidden: true },
    h("header", { class: "pv-qhead" }, ui.q, ui.qalt), ui.results, ui.resultsHidden);
  ui.stage = h("main", { class: "pv-stage" }, ui.msg, ui.lobby, ui.slide);

  ui.joinHost = h("b");
  ui.joinCode = h("b", { class: "pv-mono" });
  ui.join = h("p", { class: "pv-join" }, "Join at ", ui.joinHost, ui.joinCode);

  ui.prev = ctlButton("ctl-prev", "prev", "Previous slide", "Previous slide (← or Page Up)", prev, true);
  ui.index = h("span", { class: "pv-index", "data-testid": "slide-index" });
  ui.next = ctlButton("ctl-next", "next", "Next slide", "Next slide (→, Space or Page Down)", next, true);
  ui.lobbyBtn = ctlButton("ctl-lobby", "home", "Lobby", "Join screen (L or Home)", lobby);
  ui.resBtn = ctlButton("ctl-results", "eye", "Results", "Show or hide results (H)", toggleResults);
  ui.voteBtn = ctlButton("ctl-voting", "unlock", "Voting", "Open or close voting (V)", toggleVoting);
  ui.qrBtn = ctlButton("ctl-qr", "qr", "QR code", "Show the join QR code (Q)", () => toggleQr());
  ui.fsBtn = ctlButton("ctl-fullscreen", "expand", "Full screen", "Full screen (F)", toggleFullscreen);
  ui.hiddenBtn = ctlButton("ctl-hidden", "eyeOff", "Hidden", "Answers and words hidden from the screen", openHiddenList);
  ui.hiddenBtn.hidden = true;
  if (!document.fullscreenEnabled) { ui.fsBtn.disabled = true; ui.fsBtn.title = "Full screen is not available in this browser"; }
  ui.ctl = h("div", { class: "pv-ctl", role: "toolbar", "aria-label": "Presenter controls" },
    ui.prev, ui.index, ui.next, h("span", { class: "pv-div", "aria-hidden": "true" }),
    ui.lobbyBtn, ui.resBtn, ui.voteBtn, ui.qrBtn, ui.hiddenBtn, ui.fsBtn);

  ui.net = h("span", { class: "pv-net", hidden: true }, "Reconnecting…");
  ui.count = h("span", { class: "pv-count", "data-testid": "response-count" });
  ui.vote = h("span", { class: "pv-vstate" });
  ui.status = h("p", { class: "pv-status" }, ui.net, ui.count, ui.vote);
  ui.toasts = h("div", { class: "toasts pv-toasts", "aria-live": "polite" });
  ui.band = h("footer", { class: "pv-band" }, ui.join, ui.ctl, h("div", { class: "pv-right" }, ui.toasts, ui.status));
  ui.sr = h("p", { class: "sr-only", "aria-live": "polite" });
  document.body.replaceChildren(ui.stage, ui.band, ui.sr);
  setToastHost(ui.toasts);
}

function message(text) {
  ui.msg.replaceChildren(h("p", {}, text));
  ui.msg.hidden = false;
  ui.lobby.hidden = true;
  ui.slide.hidden = true;
}

function show(view) {
  ui.msg.hidden = true;
  ui.lobby.hidden = view !== "lobby";
  ui.slide.hidden = view !== "slide";
  document.body.classList.toggle("is-lobby", view === "lobby");
}

// ----- Rendering -----
function render(d) {
  state.live = d;
  if (state.busy === 0) state.intended = undefined;
  if (state.accent !== (d.accent || "")) { state.accent = d.accent || ""; applyAccent(state.accent); }
  ctx.langs = d.languages && d.languages.length ? d.languages : ["en", "rw"];
  document.title = `${d.title || "Presentation"} · Presenter`;
  setText(ui.joinHost, `${hostOf(d.join_url)}/`);
  setText(ui.joinCode, d.code);
  if (d.slide) renderSlide(d); else renderLobby(d);
  renderBand(d);
  announce(d);
}

function renderLobby(d) {
  show("lobby");
  state.chart = null;
  ui.results.replaceChildren();
  setText(ui.lobbyTitle, d.title || "");
  setText(ui.host, `${hostOf(d.join_url)}/`);
  setText(ui.code, d.code);
  setText(ui.joined, `${d.present || 0} joined`);
  ui.closed.hidden = d.status !== "closed";
  const src = `/qr/${encodeURIComponent(d.code)}.svg`;
  if (ui.qr.getAttribute("src") !== src) {
    ui.qr.src = src;
    ui.qr.alt = `QR code that opens ${d.join_url || ""}`;
  }
}

function renderQuestion(text) {
  const t = pickText(text, ctx.langs);
  setText(ui.q, t.text || "Untitled slide");
  ui.q.lang = t.lang;
  ui.q.classList.toggle("is-long", t.text.length > 140);
  ui.q.classList.toggle("is-xlong", t.text.length > 220);
  setText(ui.qalt, t.alt);
  ui.qalt.lang = t.altLang;
  ui.qalt.hidden = !t.alt;
}

function renderSlide(d) {
  const s = d.slide;
  show("slide");
  renderQuestion(s.text);
  ui.results.dataset.type = s.type;
  if (d.results_visible) {
    ui.resultsHidden.hidden = true;
    ui.results.hidden = false;
    if (!state.chart || state.chart.key !== chartKey(s)) {
      state.chart = createChart(s, ctx);
      ui.results.replaceChildren(state.chart.el);
    }
    state.chart.update(s.results || {}, s);
  } else {
    // Rebuilt on reveal, so the bars grow in front of the room.
    state.chart = null;
    ui.results.replaceChildren();
    ui.results.hidden = true;
    ui.resultsHidden.hidden = false;
    setText(ui.hiddenCount, `${responsesText(countOf(s))} so far`);
  }
}

function hiddenItems(slide) {
  const res = (slide && slide.results) || {};
  if (slide && slide.type === "word_cloud") return (res.hidden || []).map((w) => ({ kind: "word", word: w }));
  if (slide && slide.type === "open_text") return (res.items || []).filter((it) => it.hidden).map((it) => ({ kind: "text", item: it }));
  return [];
}

function setPressed(btn, on, label) {
  btn.setAttribute("aria-pressed", on ? "true" : "false");
  setText(btn.text, label);
}

function renderNav() {
  const all = ids();
  const cur = currentId();
  const at = cur == null ? -1 : all.indexOf(cur);
  ui.prev.disabled = cur == null;
  ui.next.disabled = at >= all.length - 1;
  ui.lobbyBtn.setAttribute("aria-pressed", cur == null ? "true" : "false");
  setText(ui.index, `${at < 0 ? "\u2013" : at + 1} / ${all.length}`);
  ui.join.classList.toggle("is-off", cur == null);
}

function renderBand(d) {
  renderNav();
  const shown = state.wantResults !== undefined ? state.wantResults : !!d.results_visible;
  setPressed(ui.resBtn, shown, shown ? "Results on" : "Results off");
  setIcon(ui.resBtn, shown ? "eye" : "eyeOff");
  const open = state.wantVoting !== undefined ? state.wantVoting : !!(d.slide && d.slide.voting_open);
  ui.voteBtn.disabled = !d.slide;
  setPressed(ui.voteBtn, open, open ? "Voting open" : "Voting closed");
  setIcon(ui.voteBtn, open ? "unlock" : "lock");
  const hidden = hiddenItems(d.slide);
  ui.hiddenBtn.hidden = !hidden.length;
  setText(ui.hiddenBtn.text, `Hidden (${hidden.length})`);
  ui.count.hidden = !d.slide;
  if (d.slide) setText(ui.count, responsesText(countOf(d.slide)));
  if (d.status === "closed") setText(ui.vote, "Presentation closed");
  else if (!ids().length && !d.slide) setText(ui.vote, "No slides yet");
  else setText(ui.vote, d.slide ? (open ? "Voting open" : "Voting closed") : "");
  ui.vote.classList.toggle("is-closed", d.status === "closed" || (!!d.slide && !open));
}

function announce(d) {
  const id = d.slide ? d.slide.id : null;
  if (id === state.announced) return;
  state.announced = id;
  if (!d.slide) { ui.sr.textContent = "Join screen"; return; }
  const at = ids().indexOf(id) + 1;
  ui.sr.textContent = `Slide ${at} of ${ids().length}: ${pickText(d.slide.text, ctx.langs).text}`;
}

// ----- Polling and control -----
async function poll() {
  clearTimeout(state.timer);
  if (!state.pid) return;
  if (state.inflight) { state.again = true; return; }
  state.inflight = true;
  const mine = state.epoch;
  let delay = POLL_MS;
  try {
    const { data, text } = await apiRaw(`/presentations/${state.pid}/live`);
    state.failures = 0;
    state.goneHits = 0;
    ui.net.hidden = true;
    // Back from the gone message: draw the payload even if it did not change meanwhile.
    if (state.gone) { state.gone = false; state.text = ""; }
    if (mine === state.epoch && state.busy === 0 && text !== state.text) {
      state.text = text;
      try { render(data); } catch (err) { console.error(err); }
    }
  } catch (err) {
    if (err.code === "unauthorized") { state.inflight = false; return; }
    if (err.status === 404 && err.code === "not_found") {
      // The app's own answer. Any other 404 (a proxy while the app restarts) counts as a failure below.
      state.failures = 0;
      state.goneHits += 1;
      ui.net.hidden = true;
      if (state.goneHits >= GONE_AFTER) gone();
    } else {
      state.goneHits = 0;
      state.failures += 1;
      if (state.failures >= 2 && !state.gone) ui.net.hidden = false;
      delay = Math.min(10000, POLL_MS * 2 ** state.failures);
    }
    if (state.gone) delay = GONE_POLL_MS;
  }
  state.inflight = false;
  if (state.again) { state.again = false; delay = 0; }
  state.timer = setTimeout(poll, document.hidden ? Math.max(delay, HIDDEN_TAB_POLL_MS) : delay);
}

function refresh() {
  state.text = "";
  poll();
}

// The poll keeps running every GONE_POLL_MS; a good reply puts the screen back.
function gone() {
  if (state.gone) return;
  state.gone = true;
  state.chart = null;
  ui.net.hidden = true;
  message("This presentation no longer exists.");
}

// Control requests run one after another; polls that started before one are ignored.
function control(body) {
  state.epoch += 1;
  state.busy += 1;
  const run = state.queue.then(async () => {
    try {
      const { data, text } = await apiRaw(`/presentations/${state.pid}/control`, { method: "POST", body });
      state.text = text;
      if (state.busy === 1) render(data); else state.live = data;
    } catch (err) {
      if (err.code !== "unauthorized") toast(err.message, { error: true });
      state.intended = undefined;
      state.text = "";
    } finally {
      state.busy -= 1;
      state.epoch += 1;
      if (state.busy === 0) {
        state.intended = undefined;
        state.wantResults = undefined;
        state.wantVoting = undefined;
        if (state.live) renderBand(state.live);
      }
    }
  });
  state.queue = run;
  return run;
}

function go(id) {
  if (!state.live || state.gone) return;
  state.intended = id;
  // Show the move at once; the reply fills in the results a moment later.
  if (id == null) {
    renderLobby(state.live);
  } else {
    const item = (state.live.outline || []).find((o) => o.id === id);
    if (item) {
      show("slide");
      renderQuestion(item.text);
      state.chart = null;
      ui.results.replaceChildren();
      ui.results.hidden = false;
      ui.resultsHidden.hidden = true;
      ui.hiddenBtn.hidden = true;
    }
  }
  renderNav();
  ui.voteBtn.disabled = true;
  ui.hiddenBtn.hidden = true;
  ui.count.hidden = id == null;
  control({ slide_id: id });
}

function next() {
  const all = ids();
  const cur = currentId();
  const at = cur == null ? -1 : all.indexOf(cur);
  if (at < all.length - 1) go(all[at + 1]);
}

function prev() {
  const cur = currentId();
  if (cur == null) return;
  const all = ids();
  const at = all.indexOf(cur);
  go(at <= 0 ? null : all[at - 1]);
}

function lobby() {
  if (currentId() != null) go(null);
}

function toggleResults() {
  if (!state.live || state.gone) return;
  const shown = state.wantResults !== undefined ? state.wantResults : !!state.live.results_visible;
  state.wantResults = !shown;
  setPressed(ui.resBtn, !shown, shown ? "Results off" : "Results on");
  control({ results_visible: !shown });
}

function toggleVoting() {
  if (!state.live || state.gone || !state.live.slide || state.intended !== undefined) return;
  const open = state.wantVoting !== undefined ? state.wantVoting : !!state.live.slide.voting_open;
  state.wantVoting = !open;
  setPressed(ui.voteBtn, !open, open ? "Voting closed" : "Voting open");
  control({ voting_open: !open });
}

function toggleFullscreen() {
  if (document.fullscreenElement) { document.exitFullscreen().catch(() => {}); return; }
  if (!document.fullscreenEnabled) return;
  document.documentElement.requestFullscreen().catch(() => toast("Full screen was blocked by the browser.", { error: true }));
}

function syncFullscreen() {
  const on = !!document.fullscreenElement;
  setPressed(ui.fsBtn, on, on ? "Exit full screen" : "Full screen");
  setIcon(ui.fsBtn, on ? "shrink" : "expand");
}

// ----- QR overlay -----
function toggleQr() {
  if (ui.qrDlg && ui.qrDlg.open) { ui.qrDlg.close(); return; }
  if (!state.live || state.gone) return;
  const d = state.live;
  ui.qrDlg = h("dialog", { class: "pv-qrdlg", "aria-label": "Join QR code" },
    h("div", { class: "pv-qrbig" }, h("img", { src: `/qr/${encodeURIComponent(d.code)}.svg`, alt: `QR code that opens ${d.join_url || ""}` })),
    h("p", { class: "pv-qrjoin" }, "Join at ", h("b", {}, `${hostOf(d.join_url)}/`), h("b", { class: "pv-mono" }, d.code)),
    h("p", { class: "pv-qrhint" }, "Press Q or Esc to close"));
  ui.qrDlg.addEventListener("click", () => ui.qrDlg.close());
  ui.qrDlg.addEventListener("close", () => { ui.qrDlg.remove(); ui.qrDlg = null; });
  document.body.append(ui.qrDlg);
  ui.qrDlg.showModal();
}

// ----- Moderation -----
async function setWord(sid, word, hidden) {
  const res = await attempt(() => api(`/slides/${sid}/hidden-words`, { method: "POST", body: { word, hidden } }));
  refresh();
  return res !== undefined;
}

async function setAnswerHidden(rid, hidden) {
  const res = await attempt(() => api(`/responses/${rid}/hide`, { method: "POST", body: { hidden } }));
  refresh();
  return res !== undefined;
}

async function hideWord(word, node) {
  const slide = state.live && state.live.slide;
  if (!slide) return;
  node.classList.add("is-going");
  if (!(await setWord(slide.id, word, true))) { node.classList.remove("is-going"); return; }
  toast(`Hidden “${word}”`, { action: { label: "Undo", run: () => setWord(slide.id, word, false) } });
}

async function hideAnswer(item, card) {
  if (item.hidden) { await setAnswerHidden(item.id, false); return; }
  card.classList.add("is-going");
  if (!(await setAnswerHidden(item.id, true))) { card.classList.remove("is-going"); return; }
  toast("Answer hidden", { action: { label: "Undo", run: () => setAnswerHidden(item.id, false) } });
}

function openHiddenList() {
  const slide = state.live && state.live.slide;
  const items = hiddenItems(slide);
  if (!items.length) return;
  const list = h("ul", { class: "pv-hlist" });
  items.forEach((it) => {
    const row = h("li", { class: "pv-hrow" });
    const showBtn = h("button", { type: "button", class: "btn btn-sm btn-outline" }, "Show");
    showBtn.addEventListener("click", async () => {
      showBtn.disabled = true;
      const ok = it.kind === "word" ? await setWord(slide.id, it.word, false) : await setAnswerHidden(it.item.id, false);
      if (ok) row.remove(); else showBtn.disabled = false;
      if (!list.children.length && dlg.open) dlg.close();
    });
    row.append(h("span", { class: it.kind === "text" ? "pv-hblur" : "pv-hword", tabindex: it.kind === "text" ? "0" : null },
      it.kind === "word" ? it.word : it.item.text), showBtn);
    list.append(row);
  });
  const close = h("button", { type: "button", class: "btn btn-ghost", onclick: () => dlg.close() }, "Close");
  const dlg = openDialog({ title: "Hidden from the screen", cls: "pv-hdlg",
    body: [h("p", { class: "dlg-text" }, "Hidden text stays blurred until you point at it. Show puts an item back on the screen."), list],
    actions: [close] });
}

// ----- Input -----
const KEYS = {
  ArrowRight: next, PageDown: next, " ": next, ArrowLeft: prev, PageUp: prev, Home: lobby,
  h: toggleResults, v: toggleVoting, q: toggleQr, f: toggleFullscreen, l: lobby,
};

function onKey(e) {
  if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.isComposing) return;
  const target = e.target instanceof Element ? e.target : null;
  if (target && target.closest("input, textarea, select, [contenteditable]")) return;
  const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
  const run = KEYS[key];
  if (!run) return;
  const openDlg = document.querySelector("dialog[open]");
  if (openDlg) {
    if (key === "q" && openDlg === ui.qrDlg) { e.preventDefault(); toggleQr(); }
    return;
  }
  if (key === " " && target && target.closest("button, a")) return;
  e.preventDefault();
  run();
}

let idleTimer = 0;
function wake() {
  document.body.classList.remove("is-idle");
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => document.body.classList.add("is-idle"), IDLE_MS);
}

// ----- Start -----
async function boot() {
  if (!/^\d{6}$/.test(code)) { message("This presenter link is not valid."); return; }
  try {
    // The contract has no lookup by code, so the list gives the id.
    const list = await api("/presentations");
    const found = (list || []).find((p) => String(p.code) === code);
    if (!found) { message("No presentation uses this code."); return; }
    state.pid = found.id;
  } catch (err) {
    if (err.code === "unauthorized") return;
    message(`${err.message} Retrying…`);
    setTimeout(boot, 3000);
    return;
  }
  poll();
}

buildShell();
syncFullscreen();
document.addEventListener("keydown", onKey);
document.addEventListener("pointermove", wake, { passive: true });
document.addEventListener("pointerdown", wake, { passive: true });
document.addEventListener("fullscreenchange", syncFullscreen);
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
wake();
boot();
