// Home page: says what Feedback is and how to join. People join through the link or QR code on the
// presenter's screen, so this page deliberately has no code box (a lone code box reads as phishing).
import { t, setLang, lang, savedLang, saveLang, paintStatic } from "./i18n.js";

const msg = document.getElementById("home-msg");
const langGroup = document.getElementById("lang");
let msgKey = "";

function paint() {
  paintStatic();
  langGroup.setAttribute("aria-label", t("lang_group"));
  langGroup.querySelectorAll("button[data-lang]").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.lang === lang()));
  });
  if (msgKey) msg.textContent = t(msgKey);
}

langGroup.addEventListener("click", (event) => {
  const b = event.target.closest("button[data-lang]");
  if (!b || b.dataset.lang === lang()) return;
  setLang(b.dataset.lang);
  saveLang(lang());
  paint();
});

setLang(savedLang() || "en");

// The server sends unknown codes back here as /?missing=123456.
if (new URLSearchParams(window.location.search).has("missing")) {
  msgKey = "code_missing";
  msg.hidden = false;
  window.history.replaceState(null, "", "/");
}
paint();
