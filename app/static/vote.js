// Vote page: follows the presenter's current slide by polling, and sends this phone's answer.
// The only identifier is a random device token kept in this browser.
import { t, setLang, lang, savedLang, saveLang, paintStatic, pick, scaleLabel, load, store, drop, LANGS } from "./i18n.js";
import { applyAccent } from "./accent.js";
import { createSelfPaced } from "./self.js";

const CODE = window.location.pathname.replace(/^\/+|\/+$/g, "");
const POLL_MS = 2000;
const HIDDEN_MS = 6000;
const FETCH_TIMEOUT_MS = 8000;
const MOVED_MS = 8000;
// The code counts as gone only after this many JSON not_found replies in a row; the gone view
// keeps checking slowly, so the page comes back by itself if the presentation answers again.
const GONE_AFTER = 3;
const GONE_MS = 15000;
const SEND_RETRIES = 3;
const WORD_MAX = 25;

const ICON = {
  check: "M5 12.5l4.5 4.5L19 7.5",
  star: "M12 2.8l2.85 5.78 6.38.93-4.62 4.5 1.09 6.35L12 17.36l-5.7 3 1.09-6.35-4.62-4.5 6.38-.93z",
  bars: "M6 20v-6M12 20V6M18 20v-9",
  alert: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 8v5M12 16h.01",
};

const $ = (id) => document.getElementById(id);
const app = $("app");
const titleEl = $("vote-title");
const langGroup = $("lang");
const movedEl = $("moved");
const netEl = $("net");
const srEl = $("sr-status");

// ---------- DOM helpers (text only goes in through textContent / text nodes) ----------
const PROPS = new Set(["hidden", "disabled", "checked", "value"]);
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (PROPS.has(k)) el[k] = v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid !== null && kid !== undefined && kid !== false) el.append(kid instanceof Node ? kid : String(kid));
  }
  return el;
}
function icon(d) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", d);
  svg.append(path);
  return svg;
}
// Text from the presentation, marked with the language it is really in.
function setText(el, picked) {
  if (el.textContent !== picked.text) el.textContent = picked.text;
  if (picked.lang !== lang()) el.setAttribute("lang", picked.lang);
  else el.removeAttribute("lang");
}
let srTimer = 0;
function announce(text) {
  clearTimeout(srTimer);
  srEl.textContent = "";
  srTimer = setTimeout(() => { srEl.textContent = text; }, 80);
}
const sleep = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
const clampInt = (v, lo, hi, dflt) => (Number.isInteger(v) ? Math.min(hi, Math.max(lo, v)) : dflt);

// ---------- Device token and stored answers ----------
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
function uuid() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") return window.crypto.randomUUID();
  const b = window.crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const x = Array.from(b, (n) => n.toString(16).padStart(2, "0")).join("");
  return `${x.slice(0, 8)}-${x.slice(8, 12)}-${x.slice(12, 16)}-${x.slice(16, 20)}-${x.slice(20)}`;
}
function deviceToken() {
  const saved = load("fb:device");
  if (saved && UUID_RE.test(saved)) return saved.toLowerCase();
  const fresh = uuid();
  store("fb:device", fresh);
  return fresh;
}
const ansKey = (slideId) => `fb:ans:${CODE}:${slideId}`;
function loadAnswer(slideId) {
  const raw = load(ansKey(slideId));
  if (raw === null) return null;
  try { return JSON.parse(raw); } catch { return null; }
}
const saveAnswer = (slideId, value) => store(ansKey(slideId), JSON.stringify(value));
const dropAnswer = (slideId) => drop(ansKey(slideId));

async function fetchTimeout(url, init = {}) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), FETCH_TIMEOUT_MS);
  try {
    return await fetch(url, { cache: "no-store", ...init, headers: { Accept: "application/json", ...(init.headers || {}) }, signal: ctl.signal });
  } finally { clearTimeout(timer); }
}

// ---------- Page state ----------
const S = {
  info: null, // last /state payload
  view: "loading", // loading | lobby | slide | closed | gone
  ui: null, // handles of the slide view
  paint: null, // repaints the current view's text (language switch)
  seenSlide: false,
  langChosen: false,
  accent: null,
  fails: 0,
  netShown: false,
  goneHits: 0, // JSON not_found replies in a row
};
// What the person picked or typed per slide and has not sent; kept while the slide is away.
const drafts = new Map();
let DEVICE = "";

// ---------- Banners ----------
function setNet(on) {
  if (on === S.netShown) return;
  S.netShown = on;
  netEl.textContent = on ? t("net_lost") : "";
  netEl.hidden = !on;
}
let movedTimer = 0;
let movedKey = "moved_on";
function showBanner(key) {
  movedKey = key;
  movedEl.textContent = t(key);
  movedEl.hidden = false;
  clearTimeout(movedTimer);
  movedTimer = setTimeout(() => { movedEl.hidden = true; movedEl.textContent = ""; }, MOVED_MS);
}
const showMoved = () => showBanner("moved_on");

// The app's own errors are JSON {"detail": code}. A proxy's are not: while the app restarts or
// redeploys, the proxy answers a plain-text 404 for a few seconds.
async function errorDetail(res) {
  if (!(res.headers.get("Content-Type") || "").includes("application/json")) return "";
  try {
    const body = await res.json();
    return body && typeof body.detail === "string" ? body.detail : "";
  } catch { return ""; }
}

// ---------- Polling ----------
let pollTimer = 0;
let inFlight = false;
let pollAgain = false;
function schedule(ms) {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(poll, ms);
}
function nextDelay() {
  if (S.view === "gone") return GONE_MS;
  if (S.fails) return Math.min(POLL_MS * S.fails, HIDDEN_MS);
  // Self-paced: nobody moves the slides, so the page only checks for edits and the end.
  const slow = document.hidden || S.view === "closed" || selfPaced.isActive();
  return slow ? HIDDEN_MS : POLL_MS;
}
async function poll() {
  clearTimeout(pollTimer);
  if (inFlight) { pollAgain = true; return; }
  inFlight = true;
  try {
    const res = await fetchTimeout(`/api/p/${CODE}/state?d=${encodeURIComponent(DEVICE)}`);
    if (!res.ok) {
      // Only the app's own not_found, several times running, means the code is gone; any other
      // 404 is handled like a lost connection below.
      if (res.status === 404 && (await errorDetail(res)) === "not_found") {
        S.goneHits += 1;
        S.fails = 0;
        setNet(false);
        if (S.goneHits >= GONE_AFTER) showGone();
        return;
      }
      throw new Error(`state ${res.status}`);
    }
    const data = await res.json();
    S.goneHits = 0;
    S.fails = 0;
    setNet(false);
    apply(data);
  } catch {
    S.goneHits = 0;
    S.fails += 1;
    if (S.view !== "gone" && (S.fails >= 2 || !S.info)) setNet(true);
  } finally {
    inFlight = false;
    if (pollAgain) { pollAgain = false; poll(); } else schedule(nextDelay());
  }
}

function apply(data) {
  if (data.mode === "self" && data.status === "open" && Array.isArray(data.slides)) {
    S.info = data;
    paintChrome();
    selfPaced.apply(data);
    return;
  }
  if (selfPaced.isActive()) { selfPaced.deactivate(); S.info = null; }
  const slide = data.status !== "closed" && data.slide && typeof data.slide === "object" ? data.slide : null;
  const target = data.status === "closed" ? "closed" : slide ? "slide" : "lobby";
  const sameSlide = (S.ui ? S.ui.slide.id : null) === (slide ? slide.id : null);
  if (S.info && data.v === S.info.v && sameSlide && target === S.view) return;
  S.info = data;
  paintChrome();
  if (target === "closed") showClosed();
  else if (target === "lobby") showLobby();
  else showSlide(slide);
}

function paintChrome() {
  const info = S.info;
  const title = String(info.title || "").trim() || "Feedback";
  if (titleEl.textContent !== title) titleEl.textContent = title;
  document.title = title === "Feedback" ? title : `${title} · Feedback`;
  const listed = (Array.isArray(info.languages) ? info.languages : []).filter((l) => LANGS.includes(l));
  const allowed = listed.length ? listed : ["en"];
  langGroup.hidden = allowed.length < 2;
  let next = lang();
  if (!S.langChosen) {
    S.langChosen = true;
    const want = savedLang();
    next = allowed.includes(want) ? want : allowed[0];
  } else if (!allowed.includes(next)) next = allowed[0];
  if (next !== lang()) { setLang(next); paintAll(); }
  const accent = typeof info.accent === "string" ? info.accent : "";
  if (accent !== S.accent) { S.accent = accent; applyAccent(accent); }
}

function paintAll() {
  paintStatic();
  langGroup.setAttribute("aria-label", t("lang_group"));
  langGroup.querySelectorAll("button[data-lang]").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.lang === lang()));
  });
  if (S.paint) S.paint();
  if (S.netShown) netEl.textContent = t("net_lost");
  if (!movedEl.hidden) movedEl.textContent = t(movedKey);
}

// ---------- Views ----------
// Replace the main view. Focus follows only when it was inside the view that goes away.
function swap(node, heading, say) {
  const active = document.activeElement;
  const focusWasInside = active && active !== document.body && app.contains(active);
  app.replaceChildren(node);
  if (window.scrollY > 0) window.scrollTo(0, 0);
  if (focusWasInside && heading) heading.focus({ preventScroll: true });
  else if (say) announce(say);
}

function leaveSlide() {
  const ui = S.ui;
  if (ui && ui.mode === "form" && drafts.has(ui.slide.id)) drafts.set(ui.slide.id, ui.widget.get());
  S.ui = null;
}

function messageCard(testid, iconName, tone) {
  const title = h("h2", { tabindex: "-1" });
  const body = h("p");
  const card = h("section", { class: "card card-border bg-base-100 thanks msg-card enter", "data-testid": testid },
    h("div", { class: `mark ${tone}` }, icon(ICON[iconName])), title, body);
  return { card, title, body };
}

function showLobby() {
  // Already waiting: only the wording may change (an edit bumps `v`); keep the card still.
  if (S.view === "lobby") { S.paint(); return; }
  leaveSlide();
  S.view = "lobby";
  const m = messageCard("lobby", "bars", "neutral");
  S.paint = () => {
    m.title.textContent = t("lobby_title");
    m.body.textContent = t(S.seenSlide ? "lobby_next" : "lobby_first");
  };
  S.paint();
  swap(m.card, m.title, `${m.title.textContent} ${m.body.textContent}`);
}

function showClosed() {
  if (S.view === "closed") return;
  leaveSlide();
  S.view = "closed";
  const m = messageCard("closed", "check", "done");
  S.paint = () => { m.title.textContent = t("closed_title"); m.body.textContent = t("closed_body"); };
  S.paint();
  swap(m.card, m.title, `${m.title.textContent} ${m.body.textContent}`);
}

// The poll keeps running here every GONE_MS; a good reply puts the page back on its own.
function showGone() {
  if (S.view === "gone") return;
  leaveSlide();
  S.view = "gone";
  setNet(false);
  const m = messageCard("gone", "alert", "neutral");
  const link = h("a", { class: "btn btn-outline", href: "/" });
  m.card.append(link);
  S.paint = () => {
    m.title.textContent = t("code_missing");
    m.body.textContent = "";
    m.body.hidden = true;
    link.textContent = t("back_home");
  };
  S.paint();
  swap(m.card, m.title, m.title.textContent);
}

// ---------- Slide view ----------
const options = (slide) => (Array.isArray(slide.options) ? slide.options : []).filter((o) => o && typeof o.id === "string");
const maxChoices = (slide) => clampInt(slide.settings && slide.settings.max_choices, 1, Math.max(1, options(slide).length), options(slide).length);
const maxWords = (slide) => clampInt(slide.settings && slide.settings.max_words, 1, 5, 3);
const maxLength = (slide) => clampInt(slide.settings && slide.settings.max_length, 20, 500, 280);

// A test answer is locked once the test is handed in, like a slide whose voting is closed.
const canVote = (slide) => slide.voting_open !== false && !selfPaced.locked(slide);
const selfMode = () => !!(S.info && S.info.mode === "self");
const sendLabel = () => t(selfMode() ? "save_next" : "send");

// Widgets are rebuilt only when this changes; wording changes are painted in place.
function widgetSig(slide) {
  if (slide.type === "single_choice" || slide.type === "multiple_choice") {
    return `${slide.type}|${options(slide).map((o) => o.id).join(",")}|${maxChoices(slide)}`;
  }
  if (slide.type === "word_cloud") return `${slide.type}|${maxWords(slide)}`;
  return String(slide.type);
}

function validFor(slide, v) {
  const ids = new Set(options(slide).map((o) => o.id));
  const strings = Array.isArray(v) && v.length > 0 && v.every((x) => typeof x === "string");
  switch (slide.type) {
    case "single_choice": return typeof v === "string" && ids.has(v);
    case "multiple_choice": return strings && v.some((x) => ids.has(x));
    case "word_cloud": return strings;
    case "open_text": return typeof v === "string" && v.trim() !== "";
    case "likert": case "star_rating": return Number.isInteger(v) && v >= 1 && v <= 5;
    case "scale_10": return Number.isInteger(v) && v >= 0 && v <= 10;
    default: return false;
  }
}

function hintFor(slide) {
  if (slide.type === "single_choice") return t("choose_one");
  if (slide.type === "multiple_choice") {
    const max = maxChoices(slide);
    return max === 1 ? t("choose_one") : t("choose_up_to", { n: max });
  }
  if (slide.type === "word_cloud") return t("words_help");
  return "";
}

function showSlide(slide) {
  if (S.ui && S.ui.slide.id === slide.id) { updateSlide(slide); return; }
  leaveSlide();
  S.view = "slide";
  S.seenSlide = true;
  const ui = buildSlide(slide);
  S.ui = ui;
  S.paint = paintSlide;
  const local = loadAnswer(slide.id);
  if (drafts.has(slide.id)) {
    ui.widget.set(drafts.get(slide.id));
  } else if (local !== null && validFor(slide, local)) {
    ui.sentValue = local;
    ui.widget.set(local);
    ui.mode = "sent";
  }
  renderMode(false);
  paintSlide();
  const kicker = ui.kicker.hidden ? "" : `${ui.kicker.textContent}. `;
  swap(ui.card, ui.heading, `${kicker}${ui.heading.textContent}`);
  checkMine(ui);
}

function updateSlide(slide) {
  const ui = S.ui;
  if (slide.type !== ui.slide.type) {
    // The type is locked on the server; if it ever changes, start this slide from scratch.
    drafts.delete(slide.id);
    S.ui = null;
    showSlide(slide);
    return;
  }
  const wasOpen = ui.votingOpen;
  ui.slide = slide;
  ui.votingOpen = canVote(slide);
  const sig = widgetSig(slide);
  if (sig !== ui.sig) {
    // Options or limits changed: rebuild the input and carry over what still fits.
    const keep = ui.widget.get();
    const hadFocus = ui.widgetHost.contains(document.activeElement);
    ui.widget = makeWidget(slide);
    ui.widgetHost.replaceChildren(ui.widget.el);
    ui.sig = sig;
    if (keep !== null) ui.widget.set(keep);
    if (drafts.has(slide.id)) drafts.set(slide.id, ui.widget.get());
    if (hadFocus && ui.mode === "form" && ui.votingOpen) ui.widget.focus();
  }
  renderMode(true);
  paintSlide();
  if (wasOpen && !ui.votingOpen) announce(t("voting_closed"));
  if (ui.mode === "sent") checkMine(ui);
}

function buildSlide(slide) {
  const ui = { slide, mode: "form", votingOpen: canVote(slide), sending: false, sends: 0,
    mineSeq: 0, sentValue: null, errKey: "" };
  ui.kicker = h("p", { class: "kicker" });
  ui.heading = h("h2", { id: "q-text", class: "question", tabindex: "-1", "data-testid": "question" });
  ui.help = h("p", { id: "q-help", class: "q-help", hidden: true });
  ui.legend = h("legend", { class: "sr-only" });
  ui.hint = h("p", { id: "q-hint", class: "q-hint" });
  ui.widget = makeWidget(slide);
  ui.sig = widgetSig(slide);
  ui.widgetHost = h("div", { class: "widget" }, ui.widget.el);
  ui.fieldset = h("fieldset", { class: "answer-set" }, ui.legend, ui.hint, ui.widgetHost);
  ui.err = h("p", { id: "q-err", class: "error", role: "alert", hidden: true });
  ui.spinner = h("span", { class: "loading loading-spinner loading-sm", "aria-hidden": "true", hidden: true });
  ui.sendText = h("span");
  ui.sendBtn = h("button", { type: "submit", class: "btn btn-primary btn-block", "data-testid": "send-btn" }, ui.spinner, ui.sendText);
  ui.sendBar = h("div", { class: "submit-bar" }, ui.sendBtn);
  ui.form = h("form", { novalidate: true, onsubmit: (e) => { e.preventDefault(); send(); } }, ui.fieldset, ui.err, ui.sendBar);
  ui.sentTitle = h("h3", { tabindex: "-1" });
  ui.summary = h("div", { class: "summary" });
  ui.changeHint = h("p", { class: "sent-hint" });
  ui.changeBtn = h("button", { type: "button", class: "btn btn-outline", "data-testid": "change-btn", onclick: change });
  ui.sentBox = h("div", { class: "thanks sent", "data-testid": "sent", hidden: true },
    h("div", { class: "mark done" }, icon(ICON.check)), ui.sentTitle, ui.summary, ui.changeHint, ui.changeBtn);
  ui.closedA = h("strong");
  ui.closedB = h("span");
  ui.closedNote = h("p", { class: "closed-note", tabindex: "-1", "data-testid": "voting-closed", hidden: true }, ui.closedA, " ", ui.closedB);
  ui.card = h("section", { class: "card card-border bg-base-100 slide-card enter", "aria-labelledby": "q-text" },
    ui.kicker, ui.heading, ui.help, h("div", { class: "answer" }, ui.form, ui.sentBox, ui.closedNote));
  return ui;
}

// Show the form or the sent box, with or without Send / Change, for the current voting state.
function renderMode(keepFocus) {
  const ui = S.ui;
  const active = document.activeElement;
  const hadFocus = keepFocus && active && ui.card.contains(active);
  const open = ui.votingOpen;
  const sent = ui.mode === "sent";
  // A one-line text answer field (the open-text box) has no group of its own.
  const isText = ui.slide.type === "open_text";
  ui.legend.hidden = isText;
  ui.form.hidden = sent;
  ui.sentBox.hidden = !sent;
  ui.fieldset.disabled = !open;
  ui.sendBar.hidden = !open;
  ui.changeBtn.hidden = !open;
  ui.changeHint.hidden = !open;
  ui.closedNote.hidden = open;
  if (!open) clearErr();
  if (sent) paintSummary();
  if (hadFocus && (!active.isConnected || active.closest("[hidden]") || active.disabled)) {
    (open ? ui.heading : ui.closedNote).focus({ preventScroll: true });
  }
}

function paintSlide() {
  const ui = S.ui;
  const s = ui.slide;
  const index = Number(s.index) || 0;
  const total = Number(s.total) || 0;
  const of = index > 0 && total > 0 ? t("q_of", { n: index, total }) : "";
  ui.kicker.textContent = s.section && of ? `${t(s.section)} · ${of}` : of;
  ui.kicker.hidden = !ui.kicker.textContent;
  const q = pick(s.text);
  setText(ui.heading, q);
  setText(ui.legend, q);
  const help = pick(s.help);
  setText(ui.help, help);
  ui.help.hidden = !help.text;
  ui.hint.textContent = hintFor(s);
  ui.hint.hidden = !ui.hint.textContent;
  const described = [ui.help.hidden ? "" : "q-help", ui.hint.hidden ? "" : "q-hint", "q-err"].filter(Boolean);
  ui.fieldset.setAttribute("aria-describedby", described.join(" "));
  ui.widget.paint(s);
  ui.sendText.textContent = ui.sending ? t("sending") : sendLabel();
  if (ui.errKey) ui.err.textContent = t(ui.errKey);
  ui.sentTitle.textContent = t("sent_title");
  ui.changeHint.textContent = t(selfMode() ? (s.quiz ? "sent_change_test" : "sent_change_self") : "sent_change");
  ui.changeBtn.textContent = t("change");
  const handedIn = selfPaced.locked(s);
  ui.closedA.textContent = t(handedIn ? "test_locked" : "voting_closed");
  ui.closedB.textContent = handedIn ? "" : t(selfMode() ? "voting_closed_self" : "wait_next");
  if (ui.mode === "sent") paintSummary();
}

function paintSummary() {
  const ui = S.ui;
  const v = ui.sentValue;
  if (v === null || !ui.widget.summary) { ui.summary.replaceChildren(); return; }
  const parts = [].concat(ui.widget.summary(v)).filter((p) => p && p.text);
  if (parts.length === 1 && ui.slide.type !== "multiple_choice" && ui.slide.type !== "word_cloud") {
    const p = h("p", { class: "answer-text" });
    setText(p, parts[0]);
    ui.summary.replaceChildren(p);
    return;
  }
  ui.summary.replaceChildren(h("ul", { class: "chips" }, parts.map((part) => { const li = h("li"); setText(li, part); return li; })));
}

function showErr(key) {
  const ui = S.ui;
  ui.errKey = key;
  ui.err.textContent = t(key);
  ui.err.hidden = false;
}
function clearErr() {
  const ui = S.ui;
  if (!ui || !ui.errKey) return;
  ui.errKey = "";
  ui.err.hidden = true;
  ui.err.textContent = "";
}
// Any pick or keystroke: remember it for this slide and clear a stale error.
function noteInput() {
  const ui = S.ui;
  if (!ui) return;
  drafts.set(ui.slide.id, ui.widget.get());
  clearErr();
}

function change() {
  const ui = S.ui;
  if (!ui || !ui.votingOpen) return;
  if (ui.sentValue !== null) ui.widget.set(ui.sentValue);
  drafts.set(ui.slide.id, ui.widget.get());
  ui.mode = "form";
  renderMode(false);
  ui.widget.focus();
}

// A phone that reloads, or whose answer was reset by the organiser, asks the server what it holds.
async function checkMine(ui) {
  ui.mineSeq += 1;
  const seq = ui.mineSeq;
  const sends = ui.sends;
  const slideId = ui.slide.id;
  let data;
  try {
    const res = await fetchTimeout(`/api/p/${CODE}/mine?d=${encodeURIComponent(DEVICE)}&slide=${encodeURIComponent(slideId)}`);
    if (!res.ok) return;
    data = await res.json();
  } catch { return; }
  if (S.ui !== ui || ui.mineSeq !== seq || ui.sends !== sends || ui.sending) return;
  const value = data && data.value !== undefined ? data.value : null;
  if (value === null) {
    dropAnswer(slideId);
    ui.sentValue = null;
    if (ui.mode === "sent") { ui.mode = "form"; renderMode(true); }
    return;
  }
  if (!validFor(ui.slide, value)) return;
  saveAnswer(slideId, value);
  ui.sentValue = value;
  if (ui.mode === "form" && !drafts.has(slideId)) {
    ui.widget.set(value);
    ui.mode = "sent";
    renderMode(true);
  } else if (ui.mode === "sent") paintSummary();
}

// ---------- Sending ----------
async function post(body) {
  for (let attempt = 0; ; attempt += 1) {
    let res = null;
    try {
      res = await fetchTimeout(`/api/p/${CODE}/respond`, { method: "POST", headers: { "Content-Type": "application/json" }, body });
    } catch { res = null; }
    if (res && res.ok) return { ok: true };
    const detail = res ? await errorDetail(res) : "";
    // Network errors, 5xx, the rate limit and a 404 that is not the app's own (a proxy while the app
    // restarts) are retried with the same uuid, so a retry never counts twice.
    const retry = !res || res.status >= 500 || res.status === 429 || (res.status === 404 && detail !== "not_found");
    if (!retry) return { ok: false, status: res.status, detail };
    if (attempt >= SEND_RETRIES) return { ok: false, status: res ? res.status : 0, detail: "" };
    await sleep(1000 * 2 ** attempt);
  }
}

function setSending(ui, on) {
  ui.sending = on;
  ui.spinner.hidden = !on;
  ui.sendText.textContent = on ? t("sending") : sendLabel();
  if (on) ui.sendBtn.setAttribute("aria-disabled", "true");
  else ui.sendBtn.removeAttribute("aria-disabled");
}

async function send() {
  const ui = S.ui;
  if (!ui || ui.sending || !ui.votingOpen || ui.mode !== "form") return;
  const value = ui.widget.get();
  if (value === null) { showErr("required"); ui.widget.focus(); return; }
  clearErr();
  setSending(ui, true);
  ui.sends += 1;
  const slideId = ui.slide.id;
  const result = await post(JSON.stringify({ uuid: uuid(), device: DEVICE, slide_id: slideId, value }));
  setSending(ui, false);
  if (result.ok) {
    saveAnswer(slideId, value);
    drafts.delete(slideId);
    if (S.ui !== ui) return;
    ui.sentValue = value;
    ui.mode = "sent";
    renderMode(false);
    if (selfPaced.isActive()) { selfPaced.sent(slideId); return; }
    ui.sentTitle.focus({ preventScroll: true });
    return;
  }
  const why = result.detail;
  const gone = result.status === 404 && why === "not_found";
  if (S.ui !== ui) {
    // The slide changed while this answer was still being sent: say it was not sent, in the banner
    // only, so nothing on the new question (or what is being typed there) is touched.
    showBanner(why === "not_current" || why === "voting_closed" || gone ? "moved_on" : "send_failed");
    return;
  }
  if (why === "submitted") { selfPaced.refresh(); return; }
  if (why === "not_current" || gone) { showMoved(); poll(); return; }
  if (why === "voting_closed") {
    ui.votingOpen = false;
    renderMode(false);
    ui.closedNote.focus({ preventScroll: true });
    poll();
    return;
  }
  if (result.status === 403) { showClosed(); poll(); return; }
  if (why === "invalid" || result.status === 422) { showErr("invalid"); poll(); return; }
  showErr("send_failed");
}

// ---------- Inputs, one per slide type ----------
function makeWidget(slide) {
  switch (slide.type) {
    case "single_choice": return choiceWidget(slide, false);
    case "multiple_choice": return choiceWidget(slide, true);
    case "word_cloud": return wordsWidget(slide);
    case "open_text": return textWidget(slide);
    case "likert": return scaleWidget(slide, true);
    case "scale_10": return scaleWidget(slide, false);
    case "star_rating": return starWidget(slide);
    default: return { el: h("div"), get: () => null, set() {}, paint() {}, focus() {}, summary: () => [] };
  }
}

// Radio-style inputs share these: the checked one, or the first, takes focus.
function focusRadio(inputs) {
  const target = inputs.find((i) => i.checked && !i.disabled) || inputs.find((i) => !i.disabled);
  if (target) target.focus();
}

function choiceWidget(slide, multi) {
  const opts = options(slide);
  const max = multi ? maxChoices(slide) : 1;
  const list = h("div", { class: multi ? "choices multi" : "choices" });
  const rows = opts.map((o) => {
    const id = `opt-${slide.id}-${o.id}`;
    const input = h("input", { type: multi ? "checkbox" : "radio", id, name: `slide-${slide.id}`, value: o.id });
    const text = h("span", { class: "otext" });
    list.append(input, h("label", { for: id, "data-testid": `option-${o.id}` }, text));
    return { o, input, text };
  });
  // At the limit, the other boxes are off until one is unticked.
  const limit = () => {
    if (!multi || max >= rows.length) return;
    const n = rows.filter((r) => r.input.checked).length;
    rows.forEach((r) => { r.input.disabled = !r.input.checked && n >= max; });
  };
  list.addEventListener("change", () => { limit(); noteInput(); });
  return {
    el: list,
    get() {
      const on = rows.filter((r) => r.input.checked).map((r) => r.o.id);
      if (multi) return on.length ? on : null;
      return on.length ? on[0] : null;
    },
    set(v) {
      const want = multi ? (Array.isArray(v) ? v : []) : [v];
      let n = 0;
      rows.forEach((r) => {
        const on = want.includes(r.o.id) && n < max;
        if (on) n += 1;
        r.input.checked = on;
      });
      limit();
    },
    paint(s) {
      const byId = new Map(options(s).map((o) => [o.id, o]));
      rows.forEach((r) => { r.o = byId.get(r.o.id) || r.o; setText(r.text, pick(r.o)); });
    },
    focus() { focusRadio(rows.map((r) => r.input)); },
    summary(v) {
      const want = new Set(Array.isArray(v) ? v : [v]);
      return rows.filter((r) => want.has(r.o.id)).map((r) => pick(r.o));
    },
  };
}

// Likert: five stacked answers, "Strongly agree" (5) first. Scale: 0-10 grid with end labels.
function scaleWidget(slide, likert) {
  const values = likert ? [5, 4, 3, 2, 1] : [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
  const grid = h("div", { class: likert ? "seg agree" : "seg c6 scale" });
  const rows = values.map((n) => {
    const id = `r-${slide.id}-${n}`;
    const input = h("input", { type: "radio", id, name: `slide-${slide.id}`, value: String(n) });
    const text = h("span");
    const extra = h("span", { class: "sr-only" });
    grid.append(input, h("label", { for: id, "data-testid": `rating-${n}` }, text, extra));
    return { n, input, text, extra };
  });
  const low = h("span");
  const high = h("span");
  const ends = likert ? null : h("div", { class: "scale-ends", "aria-hidden": "true" }, low, high);
  const el = likert ? grid : h("div", {}, grid, ends);
  el.addEventListener("change", noteInput);
  const get = () => { const r = rows.find((x) => x.input.checked); return r ? r.n : null; };
  return {
    el,
    get,
    set(v) { rows.forEach((r) => { r.input.checked = r.n === v; }); },
    paint(s) {
      const settings = s.settings || {};
      const lo = pick(settings.low_label);
      const hi = pick(settings.high_label);
      rows.forEach((r) => {
        r.text.textContent = likert ? scaleLabel("likert", r.n) : String(r.n);
        const end = r.n === 0 ? lo : r.n === 10 ? hi : null;
        r.extra.textContent = !likert && end && end.text ? `, ${end.text}` : "";
      });
      if (ends) {
        setText(low, { text: lo.text ? `0 = ${lo.text}` : "", lang: lo.lang });
        setText(high, { text: hi.text ? `10 = ${hi.text}` : "", lang: hi.lang });
        ends.hidden = !lo.text && !hi.text;
      }
    },
    focus() { focusRadio(rows.map((r) => r.input)); },
    summary(v) {
      return { text: likert ? scaleLabel("likert", v) : t("scale_of", { n: v }), lang: lang() };
    },
  };
}

function starWidget(slide) {
  const row = h("div", { class: "stars" });
  const rows = [1, 2, 3, 4, 5].map((n) => {
    const id = `s-${slide.id}-${n}`;
    const input = h("input", { type: "radio", id, name: `slide-${slide.id}`, value: String(n) });
    const name = h("span", { class: "sr-only" });
    const label = h("label", { for: id, "data-testid": `rating-${n}` }, icon(ICON.star), name);
    row.append(input, label);
    return { n, input, label, name };
  });
  const word = h("p", { class: "star-label", "aria-hidden": "true" });
  const el = h("div", {}, row, word);
  const get = () => { const r = rows.find((x) => x.input.checked); return r ? r.n : null; };
  const fill = () => {
    const v = get();
    rows.forEach((r) => r.label.classList.toggle("on", v !== null && r.n <= v));
    word.textContent = v ? scaleLabel("stars", v) : "";
  };
  el.addEventListener("change", () => { fill(); noteInput(); });
  return {
    el,
    get,
    set(v) { rows.forEach((r) => { r.input.checked = r.n === v; }); fill(); },
    paint() {
      rows.forEach((r) => { r.name.textContent = `${t("star_of", { n: r.n })}, ${scaleLabel("stars", r.n)}`; });
      fill();
    },
    focus() { focusRadio(rows.map((r) => r.input)); },
    summary(v) { return { text: `${t("star_of", { n: v })} · ${scaleLabel("stars", v)}`, lang: lang() }; },
  };
}

const normWord = (w) => String(w).trim().replace(/\s+/g, " ");

function wordsWidget(slide) {
  const count = maxWords(slide);
  const list = h("div", { class: "words" });
  const rows = Array.from({ length: count }, (_, i) => {
    const input = h("input", { type: "text", maxlength: WORD_MAX, autocomplete: "off",
      enterkeyhint: i < count - 1 ? "next" : "send", "data-testid": `word-input-${i}` });
    const counter = h("span", { class: "count", "aria-hidden": "true" });
    list.append(h("label", { class: "input w-full word" }, input, counter));
    return { input, counter };
  });
  const tally = (r) => { r.counter.textContent = `${r.input.value.length}/${WORD_MAX}`; };
  list.addEventListener("input", (e) => {
    const r = rows.find((x) => x.input === e.target);
    if (r) tally(r);
    noteInput();
  });
  // Enter moves to the next box; on the last box it sends.
  list.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    const i = rows.findIndex((x) => x.input === e.target);
    if (i < 0 || i === rows.length - 1) return;
    e.preventDefault();
    rows[i + 1].input.focus();
  });
  return {
    el: list,
    get() {
      const seen = new Set();
      const out = [];
      rows.forEach((r) => {
        const w = normWord(r.input.value).slice(0, WORD_MAX).trim();
        const key = w.toLowerCase();
        if (!w || seen.has(key)) return;
        seen.add(key);
        out.push(w);
      });
      return out.length ? out : null;
    },
    set(v) {
      const words = Array.isArray(v) ? v : [];
      rows.forEach((r, i) => { r.input.value = typeof words[i] === "string" ? words[i] : ""; tally(r); });
    },
    paint() {
      rows.forEach((r, i) => {
        const label = t("word_n", { n: i + 1 });
        r.input.setAttribute("aria-label", label);
        r.input.placeholder = label;
        tally(r);
      });
    },
    focus() { (rows.find((r) => !r.input.value) || rows[0]).input.focus(); },
    summary(v) { return (Array.isArray(v) ? v : []).map((w) => ({ text: String(w), lang: lang() })); },
  };
}

function textWidget(slide) {
  let max = maxLength(slide);
  const ta = h("textarea", { class: "textarea w-full", rows: "4", maxlength: max, "aria-labelledby": "q-text",
    "data-testid": "text-input" });
  const counter = h("p", { class: "count text-count", "aria-hidden": "true" });
  const el = h("div", { class: "text-answer" }, ta, counter);
  let sayTimer = 0;
  const tally = () => { counter.textContent = `${ta.value.length}/${max}`; };
  ta.addEventListener("input", () => {
    tally();
    noteInput();
    clearTimeout(sayTimer);
    const left = max - ta.value.length;
    if (left <= 20) sayTimer = setTimeout(() => announce(t("chars_left", { n: Math.max(0, left) })), 800);
  });
  return {
    el,
    get() { const v = ta.value.trim(); return v ? v.slice(0, max) : null; },
    set(v) { ta.value = typeof v === "string" ? v : ""; tally(); },
    paint(s) {
      max = maxLength(s);
      ta.maxLength = max;
      ta.setAttribute("aria-describedby", S.ui && !S.ui.help.hidden ? "q-help q-err" : "q-err");
      tally();
    },
    focus() { ta.focus(); },
    summary(v) { return { text: String(v), lang: lang() }; },
  };
}

// ---------- Self-paced ----------
const selfPaced = createSelfPaced({
  S, h, CODE, swap, messageCard, leaveSlide, showSlide, paintSlide, saveAnswer, fetchTimeout, errorDetail,
  announce, showClosed, showLobby, device: () => DEVICE,
});

// ---------- Start ----------
function start() {
  if (!/^\d{6}$/.test(CODE)) { window.location.replace("/"); return; }
  DEVICE = deviceToken();
  setLang(savedLang() || "en");
  paintAll();
  langGroup.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-lang]");
    if (!b || b.dataset.lang === lang()) return;
    setLang(b.dataset.lang);
    saveLang(lang());
    paintAll();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) schedule(nextDelay());
    else poll();
  });
  window.addEventListener("online", () => { poll(); });
  window.addEventListener("offline", () => { setNet(true); });
  window.addEventListener("pageshow", (e) => { if (e.persisted) poll(); });
  poll();
}

start();
