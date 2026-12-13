// Participant interface strings (English + Kinyarwanda), the current language and safe storage.
// Slide wording comes from the presentation itself; see pick() below.

const EN = {
  loading: "Loading…",
  lang_group: "Language",
  // Home
  intro: "Answer a presenter's questions from your phone while the presentation is on. Answers are anonymous.",
  how_title: "How to join",
  how_body: "Scan the QR code on the presenter's screen, or type the address shown under it into your browser.",
  fact_install: "No account and nothing to install.",
  fact_anon: "You are never asked for your name or other personal details.",
  fact_totals: "The presenter sees the combined results, not who gave which answer.",
  code_missing: "That presentation isn't open right now. Check the address on the screen.",
  // Vote
  q_of: "Question {n} of {total}",
  lobby_title: "You're in.",
  lobby_first: "The first question will appear here.",
  lobby_next: "The next question will appear here.",
  choose_one: "Choose one",
  choose_up_to: "Choose up to {n}",
  words_help: "One word or a short phrase per box",
  word_n: "Word {n}",
  chars_left: "{n} characters left",
  send: "Send",
  sending: "Sending…",
  required: "Please answer this question.",
  sent_title: "Answer sent",
  sent_change: "You can change it until voting closes.",
  change: "Change",
  voting_closed: "Voting is closed for this question.",
  wait_next: "Wait for the next question.",
  closed_title: "This presentation has ended.",
  closed_body: "Thank you for taking part.",
  moved_on: "The presenter moved on. Your answer was not sent.",
  net_lost: "No connection right now. Trying again…",
  send_failed: "Could not send. Check your connection and try again.",
  invalid: "Check your answer and send it again.",
  back_home: "Back to start",
  star_of: "{n} out of 5",
  scale_of: "{n} out of 10",
  // Self-paced
  part_poll: "Poll",
  part_test: "Test",
  back: "Back",
  next: "Next",
  step_of: "{n} of {total}",
  steps_nav: "Steps",
  saved: "Answer saved.",
  save_next: "Save and continue",
  sent_change_self: "You can change it at any time.",
  sent_change_test: "You can change it until you finish the test.",
  voting_closed_self: "Go on to the next question.",
  test_locked: "Test handed in. This answer is locked.",
  test_intro_title: "Now the test",
  test_intro_body: "{n} questions. Choose the best answer. You can go back and change answers until you press Finish test.",
  start_test: "Start the test",
  test_done_title: "Test handed in",
  test_done_body: "Your test answers can no longer be changed.",
  see_result: "See your result",
  finish_title: "Finish the test?",
  finish_body: "You answered {n} of {total} test questions. Once you finish, your test answers are locked.",
  unanswered: "Not answered yet:",
  q_n: "Question {n}",
  finish_test: "Finish test",
  all_done_title: "All done.",
  all_done_body: "Thank you for taking part.",
  score_title: "Your result",
  score_body: "You got {n} of {total} right.",
  mark_right: "right",
  mark_wrong: "wrong",
  mark_blank: "not answered",
};

// Agree-disagree labels by value 1..5, and star labels by value 1..5.
const EN_LISTS = {
  likert: ["Strongly disagree", "Disagree", "Neutral", "Agree", "Strongly agree"],
  stars: ["Very poor", "Poor", "Average", "Good", "Excellent"],
};

// Kinyarwanda already reviewed in earlier versions of this app (same meaning, reused as is).
const RW_REVIEWED = {
  loading: "Biraza…",
  choose_one: "Hitamo kimwe",
  words_help: "Ijambo rimwe cyangwa interuro ngufi muri buri kazu",
  word_n: "Ijambo {n}",
  sending: "Kohereza…",
  required: "Subiza iki kibazo.",
  closed_body: "Murakoze kwitabira.",
  all_done_body: "Murakoze kwitabira.",
  back_home: "Subira ahabanza",
  star_of: "{n} kuri 5",
};

const RW_LISTS = {
  likert: ["Sinemera na gato", "Sinemera", "Hagati", "Ndemera", "Ndemera cyane"],
  stars: ["Ni bibi cyane", "Ni bibi", "Biringaniye", "Ni byiza", "Ni byiza cyane"],
};

// RW: please review
// Every Kinyarwanda string below is new in this version and has not been checked by a speaker yet.
const RW_NEW = {
  lang_group: "Ururimi",
  intro: "Subiza ibibazo by'uyobora ikiganiro ukoresheje telefoni yawe, igihe ikiganiro kirimo kuba. Ibisubizo ntibigaragaza uwabitanze.",
  how_title: "Uko winjira",
  how_body: "Skana kode ya QR iri kuri ekarani y'uyobora ikiganiro, cyangwa wandike muri mushakisha yawe aderesi iri munsi yayo.",
  fact_install: "Nta konti ukeneye, kandi nta kintu ushyira muri telefoni.",
  fact_anon: "Ntuzigera usabwa izina ryawe cyangwa andi makuru akwerekeyeho.",
  fact_totals: "Uyobora ikiganiro abona ibisubizo byose hamwe, ntamenya uwatanze buri gisubizo.",
  code_missing: "Icyo kiganiro ntabwo gifunguye ubu. Reba aderesi iri kuri ekarani.",
  q_of: "Ikibazo cya {n} kuri {total}",
  lobby_title: "Winjiye.",
  lobby_first: "Ikibazo cya mbere kizagaragara hano.",
  lobby_next: "Ikibazo gikurikira kizagaragara hano.",
  choose_up_to: "Hitamo bitarenze {n}",
  chars_left: "Hasigaye inyuguti {n}",
  send: "Ohereza",
  sent_title: "Igisubizo cyoherejwe",
  sent_change: "Ushobora kugihindura mbere y'uko ibisubizo bifungwa.",
  change: "Hindura",
  voting_closed: "Ibisubizo kuri iki kibazo ntibikiri kwakirwa.",
  wait_next: "Tegereza ikibazo gikurikira.",
  closed_title: "Iki kiganiro cyarangiye.",
  moved_on: "Uyobora ikiganiro yakomeje. Igisubizo cyawe nticyoherejwe.",
  net_lost: "Nta murandasi uhari ubu. Turongera kugerageza…",
  send_failed: "Ntibyoherejwe. Reba murandasi wongere ugerageze.",
  invalid: "Reba igisubizo cyawe wongere ucyohereze.",
  scale_of: "{n} kuri 10",
  part_poll: "Ibitekerezo",
  part_test: "Isuzuma",
  back: "Subira inyuma",
  next: "Komeza",
  step_of: "{n} kuri {total}",
  steps_nav: "Intambwe",
  saved: "Igisubizo cyabitswe.",
  save_next: "Bika ukomeze",
  sent_change_self: "Ushobora kugihindura igihe icyo ari cyo cyose.",
  sent_change_test: "Ushobora kugihindura mbere yo gusoza isuzuma.",
  voting_closed_self: "Komeza ku kibazo gikurikira.",
  test_locked: "Isuzuma ryatanzwe. Iki gisubizo ntikigihinduka.",
  test_intro_title: "Noneho isuzuma",
  test_intro_body: "Ibibazo {n}. Hitamo igisubizo gikwiye. Ushobora gusubira inyuma ugahindura ibisubizo mbere yo gukanda Soza isuzuma.",
  start_test: "Tangira isuzuma",
  test_done_title: "Isuzuma ryatanzwe",
  test_done_body: "Ibisubizo by'isuzuma ntibigihinduka.",
  see_result: "Reba amanota yawe",
  finish_title: "Usoze isuzuma?",
  finish_body: "Wasubije ibibazo {n} kuri {total} by'isuzuma. Numara gusoza, ibisubizo by'isuzuma ntibizongera guhinduka.",
  unanswered: "Ibitarasubizwa:",
  q_n: "Ikibazo cya {n}",
  finish_test: "Soza isuzuma",
  all_done_title: "Warangije.",
  score_title: "Amanota yawe",
  score_body: "Wabonye {n} kuri {total}.",
  mark_right: "ni cyo",
  mark_wrong: "si cyo",
  mark_blank: "nta gisubizo",
};
// End of RW: please review

const STRINGS = { en: EN, rw: { ...RW_REVIEWED, ...RW_NEW } };
const LISTS = { en: EN_LISTS, rw: RW_LISTS };
export const LANGS = ["en", "rw"];

let current = "en";

export function setLang(code) {
  current = LANGS.includes(code) ? code : "en";
  document.documentElement.lang = current;
}
export function lang() { return current; }

export function t(key, vars = {}) {
  const text = STRINGS[current][key] ?? EN[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, k) => (k in vars ? String(vars[k]) : ""));
}

// Label for a 1..5 value on the agree-disagree (`likert`) or star (`stars`) scale.
export function scaleLabel(kind, n) { return (LISTS[current][kind] || EN_LISTS[kind])[n - 1] || ""; }

// Text from the presentation ({en, rw}) in the current language, falling back to the other one
// when it is empty. Returns the language actually used so the page can mark it with `lang`.
export function pick(obj) {
  const other = current === "en" ? "rw" : "en";
  const mine = String((obj && obj[current]) || "").trim();
  if (mine) return { text: mine, lang: current };
  const theirs = String((obj && obj[other]) || "").trim();
  return { text: theirs, lang: theirs ? other : current };
}

// Fill every element marked data-i18n="key" with its string.
export function paintStatic(root = document) {
  root.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
}

// localStorage can throw (private mode, storage full, blocked); the page keeps working without it.
export function load(key) {
  try { return window.localStorage.getItem(key); } catch { return null; }
}
export function store(key, value) {
  try { window.localStorage.setItem(key, value); return true; } catch { return false; }
}
export function drop(key) {
  try { window.localStorage.removeItem(key); } catch { /* storage unavailable */ }
}

export function savedLang() { const v = load("fb:lang"); return LANGS.includes(v) ? v : null; }
export function saveLang(code) { store("fb:lang", code); }
