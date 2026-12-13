// Self-paced presentations: every participant walks through the slides on their own phone, the
// poll first and then the test (slides with an answer key), and hands the test in at the end.
// vote.js keeps owning the slide card; this module adds the steps around it and the Back/Next bar.
import { t, load, store } from "./i18n.js";

/**
 * @param {object} api  What this module needs from vote.js: page state, views and helpers.
 */
export function createSelfPaced(api) {
  const { S, h, CODE, swap, messageCard, leaveSlide, showSlide, paintSlide, saveAnswer, fetchTimeout,
    errorDetail, announce, showClosed, showLobby, device } = api;
  const posKey = `fb:pos:${CODE}`;
  const P = {
    active: false,
    v: null,
    steps: [],
    key: load(posKey) || "",
    answered: new Set(), // slide ids this device has an answer for on the server
    loaded: false, // the device's answers came back once
    loading: false,
    submitted: false,
    score: null,
    submitting: false,
    errKey: "",
  };

  // ---------- Steps: poll slides, the test intro, test slides, the finish screen ----------
  function buildSteps(slides) {
    const poll = slides.filter((s) => !s.quiz);
    const quiz = slides.filter((s) => s.quiz);
    const both = poll.length > 0 && quiz.length > 0;
    const steps = [];
    const add = (list, section) => list.forEach((s, i) => {
      steps.push({ kind: "slide", key: `s${s.id}`, slide: { ...s, index: i + 1, total: list.length, section } });
    });
    add(poll, both ? "part_poll" : "");
    if (quiz.length) steps.push({ kind: "intro", key: "intro" });
    add(quiz, both ? "part_test" : "");
    steps.push({ kind: "end", key: "end" });
    return steps;
  }
  const quizSteps = () => P.steps.filter((s) => s.kind === "slide" && s.slide.quiz);
  const indexOf = (key) => P.steps.findIndex((s) => s.key === key);

  function go(key, say) {
    P.key = key;
    store(posKey, key);
    P.errKey = "";
    render(say);
  }
  function step(delta) {
    const i = indexOf(P.key);
    const next = P.steps[Math.min(P.steps.length - 1, Math.max(0, i + delta))];
    if (next) go(next.key);
  }

  // ---------- Entry points used by vote.js ----------
  function apply(data) {
    const first = !P.active;
    P.active = true;
    if (!P.loaded && !P.loading) loadAnswers();
    if (!first && data.v === P.v) return;
    P.v = data.v;
    const slides = data.slides.filter((s) => s && Number.isInteger(s.id));
    if (!slides.length) { leaveSlide(); showLobby(); return; }
    const oldIndex = Math.max(0, indexOf(P.key));
    P.steps = buildSteps(slides);
    if (indexOf(P.key) < 0) P.key = P.steps[Math.min(oldIndex, P.steps.length - 1)].key;
    render();
  }

  function deactivate() {
    if (!P.active) return;
    P.active = false;
    P.v = null;
  }

  const locked = (slide) => P.active && P.submitted && !!slide.quiz;

  // An answer was saved: remember it and move on to the next step.
  function sent(slideId) {
    P.answered.add(slideId);
    step(1);
    announce(t("saved"));
  }

  async function loadAnswers() {
    P.loading = true;
    try {
      const res = await fetchTimeout(`/api/p/${CODE}/answers?d=${encodeURIComponent(device())}`);
      if (!res.ok) return;
      const data = await res.json();
      const answers = data && typeof data.answers === "object" && data.answers ? data.answers : {};
      P.answered = new Set(Object.keys(answers).map(Number));
      for (const [id, value] of Object.entries(answers)) saveAnswer(Number(id), value);
      P.submitted = data.submitted === true;
      P.score = P.submitted && data.score ? data.score : null;
      P.loaded = true;
      if (P.active && P.steps.length) render();
    } catch { /* tried again on the next poll */ } finally { P.loading = false; }
  }

  // The server says the test is already handed in (another tab, or a reload): pick that up.
  function refresh() { P.loaded = false; loadAnswers(); }

  // ---------- Rendering ----------
  function render(say) {
    const cur = P.steps[indexOf(P.key)] || P.steps[0];
    if (!cur) return;
    if (cur.kind === "slide") renderSlide(cur.slide, say);
    else if (cur.kind === "intro") renderIntro();
    else renderEnd();
  }

  function navBar() {
    const back = h("button", { type: "button", class: "btn btn-ghost btn-sm", "data-testid": "self-back", onclick: () => step(-1) });
    const where = h("span", { class: "self-where" });
    const next = h("button", { type: "button", class: "btn btn-ghost btn-sm", "data-testid": "self-next", onclick: () => step(1) });
    const el = h("nav", { class: "self-nav" }, back, where, next);
    const paint = () => {
      const i = indexOf(P.key);
      back.textContent = `← ${t("back")}`;
      back.disabled = i <= 0;
      next.textContent = `${t("next")} →`;
      next.hidden = i >= P.steps.length - 1;
      where.textContent = t("step_of", { n: i + 1, total: P.steps.length });
      el.setAttribute("aria-label", t("steps_nav"));
    };
    return { el, paint };
  }

  function renderSlide(slide, say) {
    showSlide(slide);
    const ui = S.ui;
    if (!ui) return;
    if (!ui.selfNav) {
      ui.selfNav = navBar();
      ui.card.append(ui.selfNav.el);
    }
    S.paint = () => { paintSlide(); ui.selfNav.paint(); };
    S.paint();
    if (say) announce(say);
  }

  // A card for the steps that are not slides: a title, a body and buttons.
  function card(testid, iconName, tone) {
    leaveSlide();
    S.view = "self";
    const m = messageCard(testid, iconName, tone);
    const nav = navBar();
    return { ...m, nav };
  }

  function renderIntro() {
    const m = card("self-intro", "check", "neutral");
    const total = quizSteps().length;
    const start = h("button", { type: "button", class: "btn btn-primary", "data-testid": "start-test" });
    m.card.append(start, m.nav.el);
    S.paint = () => {
      m.title.textContent = t(P.submitted ? "test_done_title" : "test_intro_title");
      m.body.textContent = t(P.submitted ? "test_done_body" : "test_intro_body", { n: total });
      start.textContent = t(P.submitted ? "see_result" : "start_test");
      start.onclick = P.submitted ? () => go("end") : () => step(1);
      m.nav.paint();
    };
    S.paint();
    swap(m.card, m.title, `${m.title.textContent} ${m.body.textContent}`);
  }

  function renderEnd() {
    const quiz = quizSteps();
    if (!quiz.length) { renderThanks(); return; }
    if (P.submitted) { renderScore(quiz); return; }
    const m = card("self-finish", "check", "neutral");
    const missing = h("div", { class: "self-missing" });
    const err = h("p", { class: "error", role: "alert", hidden: true });
    const spinner = h("span", { class: "loading loading-spinner loading-sm", "aria-hidden": "true", hidden: true });
    const label = h("span");
    const finish = h("button", { type: "button", class: "btn btn-primary", "data-testid": "finish-test", onclick: submit },
      spinner, label);
    m.card.append(missing, err, finish, m.nav.el);
    P.finishUi = { spinner, label, err };
    S.paint = () => {
      const open = quiz.filter((s) => !P.answered.has(s.slide.id));
      m.title.textContent = t("finish_title");
      m.body.textContent = t("finish_body", { n: quiz.length - open.length, total: quiz.length });
      missing.replaceChildren(...(open.length ? [
        h("p", {}, t("unanswered")),
        h("div", { class: "self-jumps" }, open.map((s) => h("button", {
          type: "button", class: "btn btn-outline btn-sm", onclick: () => go(s.key),
        }, t("q_n", { n: s.slide.index })))),
      ] : []));
      label.textContent = P.submitting ? t("sending") : t("finish_test");
      err.textContent = P.errKey ? t(P.errKey) : "";
      err.hidden = !P.errKey;
      m.nav.paint();
    };
    S.paint();
    swap(m.card, m.title, `${m.title.textContent} ${m.body.textContent}`);
  }

  function renderThanks() {
    const m = card("self-done", "check", "done");
    m.card.append(m.nav.el);
    S.paint = () => {
      m.title.textContent = t("all_done_title");
      m.body.textContent = t("all_done_body");
      m.nav.paint();
    };
    S.paint();
    swap(m.card, m.title, `${m.title.textContent} ${m.body.textContent}`);
  }

  function renderScore(quiz) {
    const m = card("self-score", "check", "done");
    const big = h("p", { class: "self-score", "data-testid": "score" });
    const list = h("ul", { class: "self-marks" });
    m.card.insertBefore(big, m.body);
    m.card.append(list, m.nav.el);
    S.paint = () => {
      const sc = P.score || { correct: 0, total: quiz.length, items: [] };
      const byId = new Map((sc.items || []).map((it) => [it.slide_id, it]));
      m.title.textContent = t("score_title");
      big.textContent = `${sc.correct} / ${sc.total}`;
      m.body.textContent = t("score_body", { n: sc.correct, total: sc.total });
      list.replaceChildren(...quiz.map((s) => {
        const it = byId.get(s.slide.id);
        const right = !!(it && it.right);
        return h("li", { class: right ? "right" : "wrong" },
          h("span", { "aria-hidden": "true" }, right ? "✓" : "✗"), " ",
          `${t("q_n", { n: s.slide.index })}: ${t(right ? "mark_right" : it && it.answered ? "mark_wrong" : "mark_blank")}`);
      }));
      m.nav.paint();
    };
    S.paint();
    swap(m.card, m.title, `${m.title.textContent} ${big.textContent}. ${m.body.textContent}`);
  }

  async function submit() {
    if (P.submitting) return;
    P.submitting = true;
    P.errKey = "";
    const ui = P.finishUi;
    if (ui) { ui.spinner.hidden = false; ui.label.textContent = t("sending"); ui.err.hidden = true; }
    let res = null;
    try {
      res = await fetchTimeout(`/api/p/${CODE}/submit`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ device: device() }),
      });
    } catch { res = null; }
    P.submitting = false;
    if (ui) ui.spinner.hidden = true;
    if (res && res.ok) {
      P.score = await res.json();
      P.submitted = true;
      go("end", t("score_title"));
      return;
    }
    const why = res ? await errorDetail(res) : "";
    if (res && res.status === 403) { showClosed(); return; }
    P.errKey = why === "invalid" ? "invalid" : "send_failed";
    if (S.view === "self" && P.key === "end") S.paint();
  }

  return { apply, deactivate, locked, sent, refresh, isActive: () => P.active };
}
