// Admin console: presentations list and the presentation editor (Slides, Results, Settings).
// Hash routes: #/ and #/p/{id}/slides|results|settings.
import { h, icon } from "./charts.js";
import { api, attempt, toast, setToastHost, openDialog, confirmDialog, formatCode, hostOf, relTime, fullTime, copyText }
  from "./admin-api.js";
import { mountSlides } from "./editor.js";
import { mountResults } from "./admin-results.js";
import { applyAccent, resetAccent } from "./accent.js";

const app = document.getElementById("app");
setToastHost(document.getElementById("toasts"));

const TABS = [["slides", "Slides"], ["results", "Results"], ["settings", "Settings"]];
const LANG_CHOICES = [
  ["en,rw", "English and Kinyarwanda", "English first"],
  ["rw,en", "Kinyarwanda and English", "Kinyarwanda first"],
  ["en", "English only", ""],
  ["rw", "Kinyarwanda only", ""],
];
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

let meta = null;
let view = null; // { isDirty?(), stop?() } of the mounted tab
let shell = null; // header of the open presentation, reused between its tabs
let here = location.hash || "#/";
let token = 0;

function parse(hash) {
  const m = /^#\/p\/(\d+)(?:\/(slides|results|settings))?\/?$/.exec(hash || "");
  return m ? { name: "pres", id: Number(m[1]), tab: m[2] || "slides" } : { name: "list" };
}

function focusHeading() {
  const h1 = app.querySelector("h1");
  if (h1) { h1.setAttribute("tabindex", "-1"); h1.focus({ preventScroll: true }); }
  window.scrollTo(0, 0);
}

function statusBadge(status) {
  const open = status === "open";
  return h("span", { class: `ad-badge ${open ? "is-open" : "is-closed"}` }, open ? "Open" : "Closed");
}

function langPicker(name, current) {
  const value = (current && current.length ? current : ["en", "rw"]).join(",");
  return h("fieldset", { class: "ad-radios" }, h("legend", { class: "ed-label" }, "Languages on phones and on the screen"),
    LANG_CHOICES.map(([v, label, note]) => h("label", { class: "ad-radio" },
      h("input", { type: "radio", class: "radio radio-sm", name, value: v, checked: v === value }),
      h("span", {}, label, note ? h("span", { class: "ad-note" }, ` · ${note}`) : null))));
}
const pickedLangs = (form, name) => {
  const el = form.querySelector(`input[name="${name}"]:checked`);
  return (el ? el.value : "en,rw").split(",");
};

// ---------- List ----------
async function listView(my) {
  const items = await attempt(() => api("/presentations"));
  if (my !== token || items === undefined) return;
  shell = null;
  resetAccent();
  document.title = "Presentations · Feedback admin";
  const newBtn = h("button", { type: "button", class: "btn btn-primary btn-sm", "data-testid": "new-presentation", onclick: newDialog },
    icon("plus"), "New presentation");
  const head = h("div", { class: "ad-pagehead" }, h("h1", { class: "ad-h1" }, "Presentations"), newBtn);
  if (!items.length) {
    app.replaceChildren(head, h("div", { class: "ad-empty" },
      h("p", { class: "ad-empty-t" }, "No presentations yet"),
      h("p", { class: "muted" }, "Create one, add a few questions, then press Present. People join on their phones with the code on the screen.")));
    return;
  }
  const rows = items.map((p) => {
    const row = h("tr", { "data-testid": "presentation-row" },
      h("td", { class: "ad-tcell" }, h("a", { class: "ad-tlink", href: `#/p/${p.id}/slides` }, p.title || "Untitled")),
      h("td", { class: "ad-mono" }, formatCode(p.code)),
      h("td", { class: "ad-num" }, String(p.slides ?? 0)),
      h("td", { class: "ad-num" }, String(p.responses ?? 0)),
      h("td", { class: "ad-when", title: fullTime(p.updated_at) }, relTime(p.updated_at)),
      h("td", {}, statusBadge(p.status)),
      h("td", { class: "ad-acts" },
        h("a", { class: "btn btn-ghost btn-xs", href: `/present/${encodeURIComponent(p.code)}`, target: "_blank", rel: "noopener",
          "aria-label": `Present ${p.title}` }, "Present", icon("external")),
        h("button", { type: "button", class: "btn btn-ghost btn-xs", "aria-label": `Duplicate ${p.title}`, onclick: () => duplicate(p) }, "Duplicate"),
        h("button", { type: "button", class: "btn btn-ghost btn-xs text-error", "aria-label": `Delete ${p.title}`, onclick: () => removePres(p) }, "Delete")));
    return row;
  });
  const table = h("table", { class: "ad-table" },
    h("thead", {}, h("tr", {}, ["Title", "Code", "Slides", "Responses", "Updated", "Status", ""].map((t, i) =>
      h("th", { scope: "col", class: [2, 3].includes(i) ? "ad-num" : "" }, t || h("span", { class: "sr-only" }, "Actions"))))),
    h("tbody", {}, rows));
  app.replaceChildren(head, h("div", { class: "ad-tablewrap" }, table));
}

function newDialog() {
  let dlg = null;
  const title = h("input", { class: "input w-full ed-in", id: "new-title", maxlength: "200", required: true, autocomplete: "off",
    "data-testid": "title-input", placeholder: "Monday team check-in" });
  const error = h("p", { class: "ed-error", role: "alert" });
  const create = h("button", { type: "submit", class: "btn btn-primary", form: "new-form", "data-testid": "create-btn" }, "Create");
  const form = h("form", { id: "new-form", class: "ad-form", novalidate: true },
    h("div", { class: "ed-field" }, h("label", { class: "ed-label", for: "new-title" }, "Title"), title,
      h("span", { class: "ed-hint" }, "Shown on the big screen and on phones.")),
    langPicker("new-langs", ["en", "rw"]), error);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!title.value.trim()) { error.textContent = "Give the presentation a title."; title.focus(); return; }
    create.disabled = true;
    try {
      const p = await api("/presentations", { method: "POST", body: { title: title.value.trim(), languages: pickedLangs(form, "new-langs") } });
      dlg.close("ok");
      location.hash = `#/p/${p.id}/slides`;
    } catch (err) {
      error.textContent = err.message;
      create.disabled = false;
    }
  });
  dlg = openDialog({ title: "New presentation", body: [form],
    actions: [h("button", { type: "button", class: "btn btn-ghost", onclick: () => dlg.close("cancel") }, "Cancel"), create] });
  title.focus();
}

async function duplicate(p) {
  const copy = await attempt(() => api(`/presentations/${p.id}/duplicate`, { method: "POST" }));
  if (!copy) return;
  toast(`Copy created with code ${formatCode(copy.code)}`);
  location.hash = `#/p/${copy.id}/slides`;
}

async function removePres(p) {
  const ok = await confirmDialog({
    title: `Delete “${p.title}”?`,
    body: `Its ${plural(p.slides ?? 0, "slide", "slides")} and ${plural(p.responses ?? 0, "response", "responses")} are deleted too. This cannot be undone.`,
    ok: "Delete presentation", danger: true,
  });
  if (!ok) return false;
  if ((await attempt(() => api(`/presentations/${p.id}`, { method: "DELETE" }))) === undefined) return false;
  toast("Presentation deleted");
  // Nothing is left to save on a deleted presentation.
  if (view && view.stop) view.stop();
  view = null;
  if (location.hash === "#/" || location.hash === "") route(); else location.hash = "#/";
  return true;
}

// ---------- One presentation ----------
function buildShell(pres) {
  const s = { id: pres.id, tabs: new Map() };
  s.title = h("h1", { class: "ad-h1" });
  s.status = h("span", {});
  s.count = h("span", { class: "ad-meta-i" });
  s.code = h("span", { class: "ad-mono" });
  s.link = h("a", { target: "_blank", rel: "noopener" });
  s.present = h("a", { class: "btn btn-primary btn-sm", target: "_blank", rel: "noopener", "data-testid": "present-btn" },
    "Present", icon("external"));
  s.panel = h("div", { class: "ad-panel", id: "panel" });
  const nav = h("nav", { class: "ad-tabs", "aria-label": "Presentation" }, TABS.map(([key, label]) => {
    const a = h("a", { class: "ad-tab", href: `#/p/${pres.id}/${key}`, "data-testid": `tab-${key}` }, label);
    s.tabs.set(key, a);
    return a;
  }));
  s.el = h("div", { class: "ad-pres" },
    h("a", { class: "ad-crumb", href: "#/" }, icon("back"), "Presentations"),
    h("div", { class: "ad-pagehead" },
      h("div", { class: "ad-titles" }, s.title,
        h("p", { class: "ad-meta" }, s.status, h("span", { class: "ad-meta-i" }, "Code ", s.code), s.count,
          h("span", { class: "ad-meta-i ad-joinlink" }, s.link,
            h("button", { type: "button", class: "btn btn-ghost btn-xs btn-square", "aria-label": "Copy the join link", title: "Copy link",
              onclick: () => copyText(s.pres.join_url) }, icon("copy"))))),
      s.present),
    nav, s.panel);
  return s;
}

function fillShell(pres) {
  shell.pres = pres;
  shell.title.textContent = pres.title || "Untitled";
  shell.status.replaceChildren(statusBadge(pres.status));
  shell.code.textContent = formatCode(pres.code);
  shell.count.textContent = plural((pres.slides || []).length, "slide", "slides");
  shell.link.href = pres.join_url || "#";
  shell.link.textContent = String(pres.join_url || "").replace(/^https?:\/\//, "") || hostOf(pres.join_url);
  shell.present.href = `/present/${encodeURIComponent(pres.code)}`;
  applyAccent(pres.accent);
  document.title = `${pres.title || "Untitled"} · Feedback admin`;
}

async function presView(r, my) {
  let pres;
  try {
    pres = await api(`/presentations/${r.id}`);
  } catch (err) {
    if (my !== token) return;
    shell = null;
    resetAccent();
    document.title = "Not found · Feedback admin";
    app.replaceChildren(h("div", { class: "ad-empty" }, h("h1", { class: "ad-h1" }, err.code === "not_found" ? "Presentation not found" : "Could not load"),
      h("p", { class: "muted" }, err.code === "not_found" ? "It may have been deleted." : err.message),
      h("a", { class: "btn btn-sm btn-outline", href: "#/" }, "Back to presentations")));
    focusHeading();
    return;
  }
  if (my !== token) return;
  const fresh = !shell || shell.id !== pres.id;
  if (fresh) {
    shell = buildShell(pres);
    app.replaceChildren(shell.el);
  }
  fillShell(pres);
  shell.tabs.forEach((a, key) => { if (key === r.tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  const onCount = (n) => { shell.count.textContent = plural(n, "slide", "slides"); };
  if (r.tab === "slides") view = mountSlides(shell.panel, { pres, meta, onCount });
  else if (r.tab === "results") view = mountResults(shell.panel, { pres, meta });
  else view = mountSettings(shell.panel, pres);
  if (fresh) focusHeading();
}

// ---------- Settings tab ----------
function mountSettings(root, pres) {
  let saved = pres;
  let busy = false;
  const title = h("input", { class: "input w-full ed-in", id: "set-title", maxlength: "200", "data-testid": "settings-title", value: pres.title || "" });
  const langs = langPicker("set-langs", pres.languages);
  const colour = h("input", { type: "color", class: "ad-colour", id: "set-accent", value: pres.accent || "#b3401b" });
  const colourNote = h("span", { class: "ad-note" });
  let accent = pres.accent || "";
  const reset = h("button", { type: "button", class: "btn btn-ghost btn-xs", onclick: () => { accent = ""; colour.value = "#b3401b"; changed(); } }, "Use default");
  const statusSet = h("fieldset", { class: "ad-radios" }, h("legend", { class: "ed-label" }, "Status"),
    [["open", "Open", "People can join and answer."], ["closed", "Closed", "Phones show that the presentation has ended; no new answers."]]
      .map(([v, label, note]) => h("label", { class: "ad-radio" },
        h("input", { type: "radio", class: "radio radio-sm", name: "set-status", value: v, checked: pres.status === v }),
        h("span", {}, label, h("span", { class: "ad-note" }, ` · ${note}`)))));
  const modeSet = h("fieldset", { class: "ad-radios", "data-testid": "settings-mode" }, h("legend", { class: "ed-label" }, "Pace"),
    [["live", "Live", "You move the slides; phones follow the screen."],
      ["self", "Self-paced", "Each person goes through all slides on their own phone. Slides with a correct answer become a test at the end, handed in once and scored on the phone."]]
      .map(([v, label, note]) => h("label", { class: "ad-radio" },
        h("input", { type: "radio", class: "radio radio-sm", name: "set-mode", value: v, checked: (pres.mode || "live") === v }),
        h("span", {}, label, h("span", { class: "ad-note" }, ` · ${note}`)))));
  const state = h("span", { class: "ed-fstate", "aria-live": "polite" });
  const error = h("p", { class: "ed-error", role: "alert" });
  const save = h("button", { type: "submit", class: "btn btn-primary btn-sm" }, "Save settings");
  const form = h("form", { class: "ad-card ad-form", novalidate: true },
    h("h2", { class: "ed-h" }, "Settings"),
    h("div", { class: "ed-field" }, h("label", { class: "ed-label", for: "set-title" }, "Title"), title),
    langs,
    h("div", { class: "ed-field" }, h("label", { class: "ed-label", for: "set-accent" }, "Accent colour"),
      h("div", { class: "ad-colourrow" }, colour, colourNote, reset),
      h("span", { class: "ed-hint" }, "Used for buttons on phones and for the leading answer on the screen.")),
    modeSet,
    statusSet,
    h("div", { class: "sc-foot" }, save, state, error));

  const collect = () => ({
    title: title.value.trim(),
    languages: pickedLangs(form, "set-langs"),
    accent,
    mode: (form.querySelector('input[name="set-mode"]:checked') || {}).value || saved.mode || "live",
    status: (form.querySelector('input[name="set-status"]:checked') || {}).value || saved.status,
  });
  const base = () => ({ title: saved.title || "", languages: saved.languages || ["en", "rw"], accent: saved.accent || "",
    mode: saved.mode || "live", status: saved.status });
  const diff = () => {
    const now = collect();
    const was = base();
    const out = {};
    Object.keys(now).forEach((k) => { if (JSON.stringify(now[k]) !== JSON.stringify(was[k])) out[k] = now[k]; });
    return out;
  };
  const isDirty = () => !busy && Object.keys(diff()).length > 0;
  function changed() {
    colourNote.textContent = accent ? accent : "Default";
    reset.hidden = !accent;
    error.textContent = "";
    state.textContent = isDirty() ? "Unsaved changes" : "";
    state.classList.toggle("is-dirty", isDirty());
  }
  colour.addEventListener("input", () => { accent = colour.value.toLowerCase(); changed(); });
  form.addEventListener("input", changed);
  form.addEventListener("change", changed);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = diff();
    if (!Object.keys(body).length) return;
    if ("title" in body && !body.title) { error.textContent = "Give the presentation a title."; title.focus(); return; }
    if (body.status === "closed" && !(await confirmDialog({ title: "Close this presentation?",
      body: "Phones stop accepting answers and show that it has ended. You can open it again later.", ok: "Close presentation" }))) return;
    busy = true;
    save.disabled = true;
    state.textContent = "Saving…";
    try {
      saved = await api(`/presentations/${pres.id}`, { method: "PUT", body });
      accent = saved.accent || "";
      fillShell(saved);
      busy = false;
      changed();
      state.textContent = "Saved";
    } catch (err) {
      busy = false;
      error.textContent = err.message;
      state.textContent = "Not saved";
    }
    save.disabled = false;
  });

  const danger = h("section", { class: "ad-card ad-danger" }, h("h2", { class: "ed-h" }, "Copy, reset or delete"),
    dangerRow("Duplicate", "A copy with the same slides and a new code, without responses.",
      h("button", { type: "button", class: "btn btn-sm btn-outline", onclick: () => duplicate(saved) }, "Duplicate")),
    dangerRow("Reset all responses", "Deletes every answer and goes back to the lobby. Slides stay.",
      h("button", { type: "button", class: "btn btn-sm btn-outline text-error", onclick: resetAll }, "Reset all")),
    dangerRow("Delete presentation", "Deletes the slides and all responses. This cannot be undone.",
      h("button", { type: "button", class: "btn btn-sm btn-error", "data-testid": "delete-presentation",
        onclick: () => removePres({ ...saved, slides: (saved.slides || []).length,
          responses: (saved.slides || []).reduce((t, s) => t + (s.responses || 0), 0) }) }, "Delete")));

  async function resetAll() {
    const ok = await confirmDialog({ title: "Reset all responses?",
      body: "Every answer on every slide is deleted and the presentation goes back to the lobby. This cannot be undone.", ok: "Reset all", danger: true });
    if (!ok) return;
    const out = await attempt(() => api(`/presentations/${pres.id}/reset`, { method: "POST" }), "All responses deleted");
    if (out && out !== true) saved = { ...saved, slides: out.slides || saved.slides };
  }

  root.replaceChildren(h("div", { class: "ad-settings" }, form, danger));
  changed();
  return { isDirty };
}

function dangerRow(title, text, action) {
  return h("div", { class: "ad-drow" }, h("div", {}, h("p", { class: "ad-dtitle" }, title), h("p", { class: "ad-note" }, text)), action);
}

// ---------- Router ----------
async function route() {
  token += 1;
  const my = token;
  here = location.hash || "#/";
  if (view && view.stop) view.stop();
  view = null;
  const r = parse(location.hash);
  if (r.name === "pres") { await presView(r, my); return; }
  if (location.hash && location.hash !== "#/") history.replaceState(null, "", "#/");
  here = "#/";
  await listView(my);
  if (my === token) focusHeading();
}

window.addEventListener("hashchange", async () => {
  const target = location.hash || "#/";
  if (target === here) return;
  if (view && view.isDirty && view.isDirty()) {
    const ok = await confirmDialog({ title: "Leave without saving?", body: "Changes you have not saved will be lost.", ok: "Leave", danger: true });
    if (!ok) { history.replaceState(null, "", here); return; }
    if ((location.hash || "#/") !== target) return;
  }
  route();
});

window.addEventListener("beforeunload", (e) => {
  if (view && view.isDirty && view.isDirty()) { e.preventDefault(); e.returnValue = ""; }
});

async function boot() {
  try { meta = await api("/meta"); } catch { meta = null; }
  route();
}
boot();
