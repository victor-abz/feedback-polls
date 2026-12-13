// Slides tab of the admin editor: inline slide forms with a visible save state, the add-slide
// picker, slide reordering and the join panel (link, code, QR downloads).
import { h, icon, pickText } from "./charts.js";
import { api, attempt, toast, confirmDialog, openDialog, formatCode, copyText } from "./admin-api.js";

export const TYPE_INFO = {
  single_choice: { label: "Single choice", icon: "choice", hint: "Each person picks one option. Results show as bars." },
  multiple_choice: { label: "Multiple choice", icon: "multi", hint: "Each person picks one or more options." },
  word_cloud: { label: "Word cloud", icon: "cloud", hint: "Short words; the most common ones grow biggest." },
  open_text: { label: "Open text", icon: "text", hint: "Free text answers, shown as a wall of cards you can moderate." },
  likert: { label: "Agree / disagree scale", icon: "likert", hint: "Five steps from strongly disagree to strongly agree." },
  star_rating: { label: "Star rating", icon: "star", hint: "One to five stars, with the average." },
  scale_10: { label: "Scale 0 to 10", icon: "scale", hint: "A score from 0 to 10 with a label for each end." },
};
const CHOICE = new Set(["single_choice", "multiple_choice"]);
const DEFAULT_LIMITS = {
  text: 300, help: 300, option: 120, options_min: 2, options_max: 12, max_words_min: 1, max_words_max: 5,
  max_words_default: 3, max_length_min: 20, max_length_max: 500, max_length_default: 280, scale_label: 60,
};

export function limitsOf(meta) {
  const extra = (meta && meta.limits) || {};
  const out = { ...DEFAULT_LIMITS };
  Object.keys(out).forEach((k) => { if (Number.isInteger(extra[k])) out[k] = extra[k]; });
  return out;
}

export function typeLabel(type, meta) {
  const found = meta && Array.isArray(meta.types) && meta.types.find((t) => t.type === type);
  return (found && found.label) || (TYPE_INFO[type] && TYPE_INFO[type].label) || type;
}

let seq = 0;
const uid = (prefix) => `${prefix}-${(seq += 1)}`;
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function iconBtn(name, label, run) {
  return h("button", { type: "button", class: "btn btn-ghost btn-sm btn-square ed-ib", "aria-label": label, title: label, onclick: run }, icon(name));
}

function field(label, control, extra = null) {
  if (!control.id) control.id = uid("f");
  return h("div", { class: "ed-field" }, h("label", { class: "ed-label", for: control.id }, label), control, extra);
}

function counter(input, max) {
  const out = h("span", { class: "ed-count", "aria-hidden": "true" });
  const sync = () => {
    out.textContent = `${input.value.length} / ${max}`;
    out.classList.toggle("is-near", input.value.length > max * 0.9);
  };
  input.addEventListener("input", sync);
  sync();
  return { el: out, sync };
}

export function mountSlides(root, { pres, meta, onCount }) {
  const L = limitsOf(meta);
  const langs = pres.languages && pres.languages.length ? pres.languages : ["en", "rw"];
  const cards = [];
  const list = h("ol", { class: "ed-list", "aria-label": "Slides" });
  const empty = h("div", { class: "ed-empty" }, h("p", { class: "ed-empty-t" }, "No slides yet"),
    h("p", {}, "Add the first question. People answer it on their phones while it is on the big screen."));
  const status = h("p", { class: "ed-status", "aria-live": "polite" });
  const addBtn = h("button", { type: "button", class: "btn btn-outline w-full border-dashed ed-add", "data-testid": "add-slide", onclick: pickType },
    icon("plus"), "Add slide");
  const main = h("div", { class: "ed-main" },
    h("div", { class: "ed-bar" }, h("h2", { class: "ed-h" }, "Slides"), status), empty, list, addBtn);
  root.replaceChildren(h("div", { class: "ed-grid" }, main, joinPanel(pres)));

  function sync() {
    cards.forEach((c, i) => c.place(i, cards));
    empty.hidden = cards.length > 0;
    const saving = cards.some((c) => c.state === "saving");
    const dirty = cards.filter((c) => c.isDirty()).length;
    const saved = cards.filter((c) => c.id).length;
    status.classList.toggle("is-dirty", dirty > 0);
    status.replaceChildren(
      saving ? "Saving…"
        : dirty ? `${plural(dirty, "slide has", "slides have")} unsaved changes`
          : h("span", { class: "ed-ok" }, icon("check"), `${plural(saved, "slide", "slides")}, all changes saved`));
    if (onCount) onCount(saved);
  }

  function reorder(ids) {
    const rank = new Map(ids.map((id, i) => [id, i]));
    cards.sort((a, b) => (a.id == null ? 1e9 : rank.get(a.id) ?? 1e8) - (b.id == null ? 1e9 : rank.get(b.id) ?? 1e8));
    cards.forEach((c, i) => { if (list.children[i] !== c.el) list.insertBefore(c.el, list.children[i] || null); });
    sync();
  }

  function addCard(slide, open) {
    const card = makeCard(slide);
    cards.push(card);
    list.append(card.el);
    sync();
    if (open) card.expand(true);
    return card;
  }

  function pickType() {
    let dlg = null;
    const known = Object.keys(TYPE_INFO);
    const order = meta && Array.isArray(meta.types) && meta.types.length
      ? meta.types.map((t) => t.type).filter((t) => known.includes(t)) : known;
    const grid = h("div", { class: "tp-grid" }, order.map((type) => h("button", {
      type: "button", class: "tp-item", "data-testid": `type-${type}`,
      onclick: () => { dlg.close("ok"); addCard({ type, draft: true }, true); },
    }, h("span", { class: "tp-ico" }, icon(TYPE_INFO[type].icon)),
    h("span", { class: "tp-text" }, h("b", {}, typeLabel(type, meta)), h("span", {}, TYPE_INFO[type].hint)))));
    dlg = openDialog({ title: "Add a slide", wide: true, body: [grid],
      actions: [h("button", { type: "button", class: "btn btn-ghost", onclick: () => dlg.close("cancel") }, "Cancel")] });
  }

  // ----- One slide card -----
  function makeCard(slide) {
    const type = slide.type;
    const card = { id: slide.id || null, saved: slide.id ? slide : null, open: false, state: "clean", baseline: "" };
    const bodyId = uid("slide");
    let rows = [];
    let savedFlash = 0;

    const num = h("span", { class: "sc-num" });
    const title = h("span", { class: "sc-title" });
    const toggle = h("button", { type: "button", class: "sc-toggle", "aria-expanded": "false", "aria-controls": bodyId,
      onclick: () => (card.open ? collapse() : expand(false)) },
    num, h("span", { class: "sc-main" }, h("span", { class: "sc-type" }, icon(TYPE_INFO[type] ? TYPE_INFO[type].icon : "choice"),
      typeLabel(type, meta)), title), icon("down", "ico sc-chev"));
    const stateEl = h("span", { class: "sc-state" });
    const resp = h("span", { class: "sc-resp" });
    const up = iconBtn("arrowUp", "Move slide up", () => move("up"));
    const down = iconBtn("arrowDown", "Move slide down", () => move("down"));
    const del = iconBtn("trash", "Delete slide", remove);
    const head = h("div", { class: "sc-head" }, toggle, h("div", { class: "sc-aside" }, stateEl, resp, h("div", { class: "sc-tools" }, up, down, del)));

    // Fields: every slide has English and Kinyarwanda text.
    const offNote = (lang) => (langs.includes(lang) ? null : h("span", { class: "ed-off" }, "off in Settings"));
    const textEn = h("textarea", { class: "textarea w-full ed-ta", rows: "2", maxlength: String(L.text), lang: "en",
      "data-testid": "slide-text-en", placeholder: "Which topic should we start with?" });
    const textRw = h("textarea", { class: "textarea w-full ed-ta", rows: "2", maxlength: String(L.text), lang: "rw",
      "data-testid": "slide-text-rw", placeholder: "The same question in Kinyarwanda" });
    const helpEn = h("input", { class: "input w-full ed-in", maxlength: String(L.help), lang: "en", placeholder: "Optional hint under the question" });
    const helpRw = h("input", { class: "input w-full ed-in", maxlength: String(L.help), lang: "rw", placeholder: "Optional hint in Kinyarwanda" });
    const cEn = counter(textEn, L.text);
    const cRw = counter(textRw, L.text);
    const lab = (text, lang) => h("span", {}, text, " ", h("span", { class: "ed-lang" }, lang === "en" ? "English" : "Kinyarwanda"), offNote(lang));
    const fields = [
      h("div", { class: "ed-pair" }, field(lab("Question", "en"), textEn, cEn.el), field(lab("Question", "rw"), textRw, cRw.el)),
      h("div", { class: "ed-pair" }, field(lab("Help text", "en"), helpEn), field(lab("Help text", "rw"), helpRw)),
    ];

    // Options editor for choice slides.
    const optList = h("div", { class: "op-list" });
    const addOptBtn = h("button", { type: "button", class: "btn btn-sm btn-ghost op-add", "data-testid": "add-option",
      onclick: () => addOpt(null) }, icon("plus"), "Add option");
    const optNote = h("span", { class: "ed-hint" });
    if (CHOICE.has(type)) {
      fields.push(h("fieldset", { class: "ed-group" }, h("legend", { class: "ed-label" }, "Options"),
        h("p", { class: "ed-hint" }, `${L.options_min} to ${L.options_max} options. Press Enter in an option to add the next one.`),
        h("p", { class: "ed-hint" }, "To make this a test question, tick the correct answer. In a self-paced presentation, test questions come after the poll and are scored on the phone."),
        optList, h("div", { class: "op-foot" }, addOptBtn, optNote)));
    }

    // Type settings.
    let maxChoices = null;
    let maxWords = null;
    let maxLength = null;
    const scale = {};
    if (type === "multiple_choice") {
      maxChoices = h("select", { class: "select ed-sel" });
      fields.push(h("div", { class: "ed-row" }, field("Each person can choose", maxChoices)));
    } else if (type === "word_cloud") {
      maxWords = h("select", { class: "select ed-sel" });
      for (let n = L.max_words_min; n <= L.max_words_max; n += 1) maxWords.append(h("option", { value: String(n) }, plural(n, "word", "words")));
      fields.push(h("div", { class: "ed-row" }, field("Words per person", maxWords)));
    } else if (type === "open_text") {
      maxLength = h("input", { class: "input w-32 ed-num", type: "number", inputmode: "numeric",
        min: String(L.max_length_min), max: String(L.max_length_max), step: "1" });
      fields.push(h("div", { class: "ed-row" }, field("Longest answer, in characters", maxLength,
        h("span", { class: "ed-hint" }, `${L.max_length_min} to ${L.max_length_max}`))));
    } else if (type === "scale_10") {
      ["low", "high"].forEach((end) => ["en", "rw"].forEach((lang) => {
        scale[`${end}_${lang}`] = h("input", { class: "input w-full ed-in", maxlength: String(L.scale_label), lang,
          placeholder: end === "low" ? (lang === "en" ? "Not at all" : "In Kinyarwanda") : (lang === "en" ? "Completely" : "In Kinyarwanda") });
      }));
      fields.push(h("div", { class: "ed-pair" }, field(lab("Label for 0", "en"), scale.low_en), field(lab("Label for 0", "rw"), scale.low_rw)),
        h("div", { class: "ed-pair" }, field(lab("Label for 10", "en"), scale.high_en), field(lab("Label for 10", "rw"), scale.high_rw)));
    } else if (type === "likert") {
      fields.push(h("p", { class: "ed-hint ed-fixed" }, "People answer on five steps: strongly disagree, disagree, neutral, agree, strongly agree."));
    } else if (type === "star_rating") {
      fields.push(h("p", { class: "ed-hint ed-fixed" }, "People give one to five stars."));
    }

    const respNote = h("p", { class: "ed-respnote", hidden: true });
    const error = h("p", { class: "ed-error", role: "alert" });
    const saveBtn = h("button", { type: "submit", class: "btn btn-primary btn-sm", "data-testid": "save-slide" }, "Save slide");
    const discardBtn = h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: discard }, "Discard changes");
    const formState = h("span", { class: "ed-fstate", "aria-live": "polite" });
    const box = h("fieldset", { class: "ed-box" }, respNote, fields);
    const form = h("form", { class: "sc-form", novalidate: true }, box,
      h("div", { class: "sc-foot" }, saveBtn, discardBtn, formState, error));
    const body = h("div", { class: "sc-body", id: bodyId, hidden: true }, form);
    card.el = h("li", { class: "sc" }, head, body);

    // ----- Options -----
    function renumber() {
      rows.forEach((r, i) => {
        r.num.textContent = String(i + 1);
        r.en.setAttribute("aria-label", `Option ${i + 1} in English`);
        r.rw.setAttribute("aria-label", `Option ${i + 1} in Kinyarwanda`);
        r.ok.setAttribute("aria-label", `Option ${i + 1} is a correct answer`);
        r.up.disabled = i === 0;
        r.down.disabled = i === rows.length - 1;
        r.del.disabled = rows.length <= L.options_min;
      });
      addOptBtn.disabled = rows.length >= L.options_max;
      optNote.textContent = rows.length >= L.options_max ? `${L.options_max} options is the maximum.` : "";
      fillMaxChoices();
    }

    // New options get their id here, so a correct answer can point at them before the first save.
    function newOptionId() {
      let oid = "";
      do { oid = `o${Math.random().toString(16).slice(2, 8).padEnd(6, "0")}`; } while (rows.some((r) => r.id === oid));
      return oid;
    }

    function optionRow(opt, correct = false) {
      const row = { id: opt.id || newOptionId() };
      row.num = h("span", { class: "op-num", "aria-hidden": "true" });
      row.en = h("input", { class: "input w-full ed-in", maxlength: String(L.option), lang: "en", "data-testid": "option-input",
        placeholder: "Option in English", value: opt.en || "" });
      row.rw = h("input", { class: "input w-full ed-in", maxlength: String(L.option), lang: "rw", "data-testid": "option-input-rw",
        placeholder: "In Kinyarwanda", value: opt.rw || "" });
      row.up = iconBtn("arrowUp", "Move option up", () => moveOpt(row, -1));
      row.down = iconBtn("arrowDown", "Move option down", () => moveOpt(row, 1));
      row.del = iconBtn("close", "Remove option", () => removeOpt(row));
      row.ok = h("input", { type: "checkbox", class: "checkbox checkbox-xs checkbox-success", "data-testid": "option-correct", checked: correct });
      row.ok.addEventListener("change", () => {
        if (row.ok.checked && type === "single_choice") rows.forEach((r) => { if (r !== row) r.ok.checked = false; });
      });
      row.okLabel = h("label", { class: "op-ok", title: "Correct answer" }, row.ok, h("span", {}, "Correct"));
      row.el = h("div", { class: "op-row" }, row.num, row.en, row.rw,
        h("div", { class: "op-tools" }, row.okLabel, row.up, row.down, row.del));
      [row.en, row.rw].forEach((input) => input.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" || e.isComposing || e.metaKey || e.ctrlKey) return;
        e.preventDefault();
        if (rows.length < L.options_max) addOpt(row, input.lang);
      }));
      return row;
    }

    function setOptions(options, correct) {
      const keys = new Set([].concat(correct || []));
      rows = [];
      options.forEach((o) => { rows.push(optionRow(o, !!o.id && keys.has(o.id))); });
      optList.replaceChildren(...rows.map((r) => r.el));
      renumber();
    }

    function addOpt(after, lang = "en") {
      if (rows.length >= L.options_max) return;
      const row = optionRow({});
      const at = after ? rows.indexOf(after) + 1 : rows.length;
      rows.splice(at, 0, row);
      optList.insertBefore(row.el, optList.children[at] || null);
      renumber();
      (lang === "rw" ? row.rw : row.en).focus();
      changed();
    }

    function moveOpt(row, step) {
      const from = rows.indexOf(row);
      const to = from + step;
      if (to < 0 || to >= rows.length) return;
      const focused = document.activeElement;
      rows.splice(from, 1);
      rows.splice(to, 0, row);
      rows.forEach((r, i) => { if (optList.children[i] !== r.el) optList.insertBefore(r.el, optList.children[i] || null); });
      renumber();
      // Keep focus on the button that moved; at an edge, move it to the other arrow.
      const btn = step < 0 ? row.up : row.down;
      (btn.disabled ? (step < 0 ? row.down : row.up) : btn === focused || !focused ? btn : focused).focus();
      changed();
    }

    function removeOpt(row) {
      if (rows.length <= L.options_min) return;
      const at = rows.indexOf(row);
      rows.splice(at, 1);
      row.el.remove();
      renumber();
      const nextRow = rows[Math.min(at, rows.length - 1)];
      if (nextRow) nextRow.en.focus();
      changed();
    }

    function fillMaxChoices(value) {
      if (!maxChoices) return;
      const keep = value !== undefined ? value : maxChoices.value;
      const n = rows.length;
      const opts = [h("option", { value: "" }, "Any number of options")];
      for (let i = 1; i < n; i += 1) opts.push(h("option", { value: String(i) }, i === 1 ? "Up to 1 option" : `Up to ${i} options`));
      maxChoices.replaceChildren(...opts);
      maxChoices.value = keep !== "" && keep != null && Number(keep) < n ? String(keep) : "";
    }

    // ----- Values -----
    function fill(s) {
      const settings = s.settings || {};
      textEn.value = (s.text && s.text.en) || "";
      textRw.value = (s.text && s.text.rw) || "";
      helpEn.value = (s.help && s.help.en) || "";
      helpRw.value = (s.help && s.help.rw) || "";
      cEn.sync();
      cRw.sync();
      if (CHOICE.has(type)) setOptions(s.options && s.options.length ? s.options : [{}, {}], settings.correct);
      if (maxChoices) fillMaxChoices(settings.max_choices == null ? "" : String(settings.max_choices));
      if (maxWords) maxWords.value = String(settings.max_words || L.max_words_default);
      if (maxLength) maxLength.value = String(settings.max_length || L.max_length_default);
      if (type === "scale_10") {
        ["low", "high"].forEach((end) => ["en", "rw"].forEach((lang) => {
          const pair = settings[`${end}_label`] || {};
          scale[`${end}_${lang}`].value = pair[lang] || "";
        }));
      }
      const n = (s.responses) || 0;
      respNote.hidden = !n;
      respNote.textContent = n ? `${plural(n, "person has", "people have")} answered this slide. Answers stay linked to the options you keep.` : "";
      card.baseline = JSON.stringify(collect());
      error.textContent = "";
      updateHead();
    }

    function collect() {
      const pair = (a, b) => ({ en: a.value.trim(), rw: b.value.trim() });
      const out = { text: pair(textEn, textRw), help: pair(helpEn, helpRw) };
      if (CHOICE.has(type)) {
        const kept = rows.filter((r) => r.en.value.trim() || r.rw.value.trim());
        out.options = kept.map((r) => ({ id: r.id, en: r.en.value.trim(), rw: r.rw.value.trim() }));
        const right = kept.filter((r) => r.ok.checked).map((r) => r.id);
        out.settings = { correct: type === "single_choice" ? (right[0] || null) : right };
      }
      if (maxChoices) out.settings = { ...out.settings, max_choices: maxChoices.value === "" ? null : Number(maxChoices.value) };
      if (maxWords) out.settings = { max_words: Number(maxWords.value) };
      if (maxLength) out.settings = { max_length: Math.round(Number(maxLength.value)) };
      if (type === "scale_10") out.settings = { low_label: pair(scale.low_en, scale.low_rw), high_label: pair(scale.high_en, scale.high_rw) };
      return out;
    }

    function validate(v) {
      if (!v.text.en && !v.text.rw) return [textEn, "Write the question in English or Kinyarwanda."];
      if (CHOICE.has(type)) {
        if (v.options.length < L.options_min) {
          const blank = rows.find((r) => !r.en.value.trim() && !r.rw.value.trim());
          return [blank ? blank.en : addOptBtn, `Give at least ${L.options_min} options a label.`];
        }
        if (v.options.length > L.options_max) return [addOptBtn, `Use at most ${L.options_max} options.`];
        const right = [].concat(v.settings.correct || []);
        const top = v.settings.max_choices;
        if (type === "multiple_choice" && top != null && right.length > top) {
          return [maxChoices, `You marked ${right.length} correct answers but people can choose only ${top}.`];
        }
      }
      if (maxLength) {
        const n = v.settings.max_length;
        if (!Number.isFinite(n) || n < L.max_length_min || n > L.max_length_max) {
          return [maxLength, `The longest answer must be between ${L.max_length_min} and ${L.max_length_max} characters.`];
        }
      }
      return null;
    }

    card.isDirty = () => card.state !== "saving" && JSON.stringify(collect()) !== card.baseline;

    function updateHead() {
      const t = pickText({ en: textEn.value, rw: textRw.value }, langs);
      title.textContent = t.text || "New question";
      title.classList.toggle("is-empty", !t.text);
      const n = card.saved ? card.saved.responses || 0 : 0;
      resp.textContent = card.id ? plural(n, "response", "responses") : "";
    }

    function setState(next) {
      card.state = next;
      clearTimeout(savedFlash);
      const dirty = next === "clean" && card.isDirty();
      const label = next === "saving" ? "Saving…" : next === "error" ? "Not saved"
        : next === "saved" ? "Saved" : !card.id ? "New, not saved" : dirty ? "Unsaved changes" : "";
      stateEl.textContent = label;
      formState.textContent = label;
      card.el.dataset.state = next === "clean" ? (!card.id ? "new" : dirty ? "dirty" : "clean") : next;
      saveBtn.disabled = next === "saving";
      discardBtn.textContent = card.id ? "Discard changes" : "Discard slide";
      discardBtn.hidden = !!card.id && !dirty && next !== "error";
      if (next === "saved") savedFlash = setTimeout(() => setState("clean"), 2500);
      sync();
    }

    function changed() {
      updateHead();
      error.textContent = "";
      if (card.state !== "saving") setState("clean");
    }

    async function save() {
      if (card.state === "saving") return;
      const value = collect();
      const problem = validate(value);
      if (problem) { error.textContent = problem[1]; problem[0].focus(); return; }
      const focused = card.el.contains(document.activeElement) ? document.activeElement : null;
      setState("saving");
      box.disabled = true;
      try {
        // The body never carries hidden_words: the server keeps the stored list when the field is
        // left out, so a word hidden on the presenter screen meanwhile is not brought back.
        const saved = card.id
          ? await api(`/slides/${card.id}`, { method: "PUT", body: value })
          : await api(`/presentations/${pres.id}/slides`, { method: "POST", body: { type, ...value } });
        card.id = saved.id;
        card.saved = saved;
        card.el.dataset.id = String(saved.id);
        box.disabled = false;
        fill(saved);
        setState("saved");
      } catch (err) {
        box.disabled = false;
        error.textContent = err.message;
        setState("error");
      }
      if (focused && focused.isConnected && !focused.disabled) focused.focus();
    }

    async function discard() {
      if (!card.id) { await remove(); return; }
      fill(card.saved);
      setState("clean");
    }

    async function remove() {
      if (!card.id) {
        if (card.isDirty() && !(await confirmDialog({ title: "Discard this new slide?", body: "It has not been saved yet.", ok: "Discard slide", danger: true }))) return;
        drop();
        return;
      }
      const n = (card.saved && card.saved.responses) || 0;
      const at = cards.indexOf(card) + 1;
      const ok = await confirmDialog({
        title: `Delete slide ${at}?`,
        body: n ? `Its ${plural(n, "response", "responses")} will be deleted too. This cannot be undone.` : "This cannot be undone.",
        ok: "Delete slide", danger: true,
      });
      if (!ok) return;
      if ((await attempt(() => api(`/slides/${card.id}`, { method: "DELETE" }))) === undefined) return;
      drop();
      toast("Slide deleted");
    }

    function drop() {
      const at = cards.indexOf(card);
      cards.splice(at, 1);
      card.el.remove();
      sync();
      const nextCard = cards[Math.min(at, cards.length - 1)];
      (nextCard ? nextCard.toggle : addBtn).focus();
    }

    async function move(dir) {
      if (!card.id) return;
      const result = await attempt(() => api(`/slides/${card.id}/move`, { method: "POST", body: { dir } }));
      if (!result || !Array.isArray(result.slides)) return;
      result.slides.forEach((s) => {
        const other = cards.find((c) => c.id === s.id);
        if (other && other.saved) other.saved.responses = s.responses;
      });
      reorder(result.slides.map((s) => s.id));
      const btn = dir === "up" ? up : down;
      (btn.disabled ? (dir === "up" ? down : up) : btn).focus();
    }

    function expand(focusText) {
      card.open = true;
      body.hidden = false;
      toggle.setAttribute("aria-expanded", "true");
      card.el.classList.add("is-open");
      cards.forEach((c) => { if (c !== card && c.open && !c.isDirty() && c.id) c.collapse(); });
      if (focusText) { textEn.focus(); card.el.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
    }

    function collapse() {
      card.open = false;
      body.hidden = true;
      toggle.setAttribute("aria-expanded", "false");
      card.el.classList.remove("is-open");
    }

    card.place = (i, all) => {
      num.textContent = String(i + 1);
      up.disabled = !card.id || i === 0 || !all[i - 1].id;
      down.disabled = !card.id || i === all.length - 1 || !all[i + 1].id;
    };
    card.expand = expand;
    card.collapse = collapse;
    card.toggle = toggle;

    form.addEventListener("submit", (e) => { e.preventDefault(); save(); });
    form.addEventListener("input", changed);
    form.addEventListener("change", changed);
    form.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); save(); }
    });

    fill(slide.id ? slide : { type, options: [{}, {}], settings: {} });
    if (!slide.id) card.baseline = "";
    setState("clean");
    return card;
  }

  (pres.slides || []).slice().sort((a, b) => a.position - b.position).forEach((s) => addCard(s, false));
  sync();

  return {
    isDirty: () => cards.some((c) => c.isDirty()),
  };
}

function joinPanel(pres) {
  const url = pres.join_url || "";
  const code = encodeURIComponent(pres.code);
  return h("aside", { class: "ed-side" },
    h("div", { class: "jp" },
      h("h2", { class: "jp-h" }, "Join"),
      h("p", { class: "jp-k" }, "Code"),
      h("p", { class: "jp-code" }, formatCode(pres.code)),
      h("p", { class: "jp-k" }, "Link"),
      h("div", { class: "jp-link" },
        h("a", { href: url, target: "_blank", rel: "noopener" }, url.replace(/^https?:\/\//, "")),
        h("button", { type: "button", class: "btn btn-ghost btn-sm btn-square", "aria-label": "Copy the join link", title: "Copy link",
          onclick: () => copyText(url) }, icon("copy"))),
      h("img", { class: "jp-qr", src: `/qr/${code}.svg`, alt: `QR code that opens ${url}`, width: "176", height: "176" }),
      h("p", { class: "jp-k" }, "Download the QR code"),
      h("div", { class: "jp-dl" },
        h("a", { class: "btn btn-sm btn-outline", href: `/qr/${code}.png`, download: `join-${pres.code}.png` }, icon("download"), "PNG"),
        h("a", { class: "btn btn-sm btn-outline", href: `/qr/${code}.svg`, download: `join-${pres.code}.svg` }, icon("download"), "SVG"))));
}
