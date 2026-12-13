"""Browser end-to-end run (visible browser) for the participant, presenter and admin pages.

Usage:
    FB_BASE=http://127.0.0.1:8765 FB_ADMIN_PASSWORD=... python tests/e2e_playwright.py [tag]

The admin builds a presentation (one slide in the editor, the rest through the admin API), the
presenter opens it, three phone contexts join by code and answer every slide type, then the run
checks moderation, voting control, language, the CSV and the results. The presentation it creates
is titled "ZZ e2e ..." and is deleted at the end, so the run leaves nothing behind.
Screenshots go to shots/<tag>/.
"""
from __future__ import annotations

import csv
import io
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from playwright.sync_api import BrowserContext, ConsoleMessage, Page, expect, sync_playwright

BASE = os.environ.get("FB_BASE", "http://127.0.0.1:8765").rstrip("/")
PASSWORD = os.environ["FB_ADMIN_PASSWORD"]
TAG = sys.argv[1] if len(sys.argv) > 1 else "local"
SHOTS = Path(__file__).resolve().parent.parent / "shots" / TAG
TITLE = f"ZZ e2e {TAG} {time.strftime('%H%M%S')}"
WAIT = 12_000  # phones poll every 2 s, the presenter every 1.5 s
PHONES = 3
results: list[tuple[str, bool, str]] = []
errors: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)


def step(name: str, action: Callable[[], Any]) -> Any:
    """Run one browser step; a timeout or failed expectation becomes a FAIL line, not a crash."""
    try:
        out = action()
        check(name, True)
        return out
    except Exception as exc:  # noqa: BLE001 - every failure is reported, then the run goes on
        check(name, False, str(exc).splitlines()[0][:160])
        return None


def shot(page: Page, name: str) -> None:
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=False)


def caused_on_purpose(msg: ConsoleMessage) -> bool:
    """Failed loads the test provokes: the unknown code, the late answer, the cut-off poll."""
    if not msg.text.startswith("Failed to load resource"):
        return False
    url = msg.location.get("url", "")
    return ("/api/p/000000" in url
            or (url.endswith("/respond") and "409" in msg.text)
            or ("/state" in url and "ERR_FAILED" in msg.text))


def watch(page: Page, label: str) -> Page:
    page.on("pageerror", lambda exc: errors.append(f"{label}: {exc}"))
    page.on("console", lambda msg: errors.append(f"{label}: {msg.text} {msg.location.get('url', '')}")
            if msg.type == "error" and not caused_on_purpose(msg) else None)
    return page


class Admin:
    """Admin API calls made with the logged-in browser context's cookie."""

    def __init__(self, ctx: BrowserContext) -> None:
        self.req = ctx.request

    def call(self, method: str, path: str, data: Any = None) -> Any:
        res = self.req.fetch(f"{BASE}/admin/api{path}", method=method, data=data,
                             headers={"Origin": BASE})
        if res.status >= 400:
            raise RuntimeError(f"{method} {path} -> {res.status} {res.text()[:120]}")
        return res.json() if res.status != 204 else None

    def find(self, title: str) -> dict[str, Any] | None:
        return next((p for p in self.call("GET", "/presentations") if p["title"] == title), None)


def pair(en: str, rw: str = "") -> dict[str, str]:
    return {"en": en, "rw": rw}


API_SLIDES = [
    {"type": "multiple_choice", "text": pair("Which parts were most useful?"),
     "options": [pair("Examples"), pair("Practice"), pair("Discussion")],
     "settings": {"max_choices": 2}},
    {"type": "word_cloud", "text": pair("One or two words for today?"),
     "settings": {"max_words": 2}},
    {"type": "open_text", "text": pair("What should we improve?", "Ni iki cyanozwa?")},
    {"type": "likert", "text": pair("The pace was right for me.")},
    {"type": "star_rating", "text": pair("Overall, how would you rate it?")},
    {"type": "scale_10", "text": pair("How likely are you to recommend it?"),
     "settings": {"low_label": pair("Not likely"), "high_label": pair("Very likely")}},
]


def ctl(page: Page, name: str) -> None:
    """Presenter controls appear on mouse move."""
    page.mouse.move(640, 600)
    page.mouse.move(660, 650)
    page.get_by_test_id(f"ctl-{name}").click()


def send(phone: Page) -> None:
    phone.get_by_test_id("send-btn").click()
    expect(phone.get_by_test_id("sent")).to_be_visible(timeout=WAIT)


def answer(phone: Page, slide: dict[str, Any], i: int) -> None:
    kind, oids = slide["type"], [o["id"] for o in slide["options"]]
    if kind == "single_choice":
        phone.get_by_test_id(f"option-{oids[i % len(oids)]}").click()
    elif kind == "multiple_choice":
        phone.get_by_test_id(f"option-{oids[0]}").click()
        phone.get_by_test_id(f"option-{oids[1]}").click()
    elif kind == "word_cloud":
        words = [["Clear", "useful"], ["clear"], ["Practical"]][i]
        for n, word in enumerate(words):
            phone.get_by_test_id(f"word-input-{n}").fill(word)
    elif kind == "open_text":
        phone.get_by_test_id("text-input").fill(f"Phone {i + 1}: more practice time, please.")
    else:
        value = {"likert": [4, 5, 2], "star_rating": [5, 4, 5], "scale_10": [7, 9, 10]}[kind][i]
        phone.get_by_test_id(f"rating-{value}").click()
    send(phone)


def build(page: Page, admin: Admin) -> dict[str, Any]:
    """Create the presentation and its first slide in the admin UI, the rest via the API."""
    page.goto(f"{BASE}/admin")
    page.get_by_test_id("new-presentation").click()
    page.get_by_test_id("title-input").fill(TITLE)
    page.get_by_test_id("create-btn").click()
    page.get_by_test_id("add-slide").click()
    page.get_by_test_id("type-single_choice").click()
    page.get_by_test_id("slide-text-en").fill("Which session format suits you best?")
    page.get_by_test_id("slide-text-rw").fill("Ni ubuhe buryo bukunogeye?")
    inputs = page.get_by_test_id("option-input")
    while inputs.count() < 3:
        page.get_by_test_id("add-option").click()
    for n, label in enumerate(["Morning", "Afternoon", "Evening"]):
        inputs.nth(n).fill(label)
    page.get_by_test_id("save-slide").click()
    expect(page.get_by_test_id("save-slide")).to_be_enabled(timeout=WAIT)
    shot(page, "admin-editor")
    found = admin.find(TITLE)
    assert found, "presentation not in the admin list"
    pres = admin.call("GET", f"/presentations/{found['id']}")
    assert len(pres["slides"]) == 1 and pres["slides"][0]["type"] == "single_choice", pres["slides"]
    assert [o["en"] for o in pres["slides"][0]["options"]][:3] == ["Morning", "Afternoon", "Evening"]
    for item in API_SLIDES:
        admin.call("POST", f"/presentations/{pres['id']}/slides", item)
    return admin.call("GET", f"/presentations/{pres['id']}")


def join(phone: Page, code: str) -> None:
    # People join through the link or QR code on the screen; the home page has no code box.
    phone.goto(f"{BASE}/{code}")
    expect(phone).to_have_url(re.compile(rf"/{code}$"), timeout=WAIT)
    expect(phone.get_by_test_id("lobby")).to_be_visible(timeout=WAIT)


def run_slides(present: Page, phones: list[Page], admin: Admin, pres: dict[str, Any]) -> None:
    pid = pres["id"]
    for index, slide in enumerate(pres["slides"], start=1):
        kind = slide["type"]
        ctl(present, "next")
        expect(present.get_by_test_id("slide-question")).to_contain_text(
            slide["text"]["en"], timeout=WAIT)
        for phone in phones:
            expect(phone.get_by_test_id("question")).to_contain_text(
                slide["text"]["en"], timeout=WAIT)
        check(f"slide {index} ({kind}) reached every phone", True)
        if kind == "single_choice":
            phones[1].get_by_test_id("lang-rw").click()
            step("phone switches the question to Kinyarwanda", lambda s=slide: expect(
                phones[1].get_by_test_id("question")).to_contain_text(s["text"]["rw"]))
            phones[1].get_by_test_id("lang-en").click()
        if kind == "likert":
            ctl(present, "voting")
            step("closing voting reaches the phone", lambda: expect(
                phones[2].get_by_test_id("voting-closed")).to_be_visible(timeout=WAIT))
            ctl(present, "voting")
            step("reopening voting brings the question back", lambda: expect(
                phones[2].get_by_test_id("question")).to_be_visible(timeout=WAIT))
        for i, phone in enumerate(phones):
            step(f"phone {i + 1} answers {kind}",
                 lambda p=phone, i=i, s=slide: answer(p, s, i))
        shot(phones[0], f"phone-slide-{index}-{kind}")
        step(f"presenter counts 3 responses on {kind}", lambda: expect(
            present.get_by_test_id("response-count")).to_contain_text(
                re.compile(r"\b3\b"), timeout=WAIT))
        if kind == "single_choice":
            def change(s: dict[str, Any] = slide) -> None:
                phones[0].get_by_test_id("change-btn").click()
                phones[0].get_by_test_id(f"option-{s['options'][1]['id']}").click()
                send(phones[0])
            step("phone 1 changes its answer", change)
            ctl(present, "results")
            step("results can be hidden", lambda: expect(
                present.get_by_test_id("results-hidden")).to_be_visible(timeout=WAIT))
            ctl(present, "results")
            step("results come back", lambda: expect(
                present.get_by_test_id("results")).to_be_visible(timeout=WAIT))
        if kind == "word_cloud":
            step("presenter hides a word", lambda: present.get_by_test_id("word").filter(
                has_text=re.compile(r"\bclear\b", re.IGNORECASE)).first.click())
        if kind == "open_text":
            step("presenter shows 3 text cards", lambda: expect(
                present.get_by_test_id("text-card")).to_have_count(3, timeout=WAIT))
            step("presenter hides a text card", lambda: present.get_by_test_id(
                "text-card").first.get_by_test_id("text-hide").click())
        shot(present, f"present-slide-{index}-{kind}")
    check_results(admin, pid, pres)


def check_results(admin: Admin, pid: int, pres: dict[str, Any]) -> None:
    time.sleep(1)
    out = {s["type"]: s["results"] for s in admin.call("GET", f"/presentations/{pid}/results")["slides"]}
    single = [o["count"] for o in out["single_choice"]["options"]]
    check("single choice keeps one answer per phone, changed answer counted", single == [0, 2, 1],
          str(single))
    multi = [o["count"] for o in out["multiple_choice"]["options"]]
    check("multiple choice counts", multi == [3, 3, 0], str(multi))
    words = {w["text"]: w["count"] for w in out["word_cloud"]["words"]}
    check("hidden word left out of the cloud", "clear" not in words
          and "clear" in out["word_cloud"]["hidden"], f"{words} hidden={out['word_cloud']['hidden']}")
    hidden = [t["hidden"] for t in out["open_text"]["items"]]
    check("one text answer hidden", sorted(hidden) == [False, False, True], str(hidden))
    check("likert mean and agree", (out["likert"]["mean"], out["likert"]["agree_pct"]) == (3.7, 67),
          str(out["likert"]))
    check("star mean", out["star_rating"]["mean"] == 4.7, str(out["star_rating"]))
    check("scale mean", out["scale_10"]["mean"] == 8.7, str(out["scale_10"]))


def moved_on(present: Page, phone: Page, pres: dict[str, Any]) -> None:
    """Freeze the phone's polling, move the presenter, then send: the phone must say it moved on."""
    ctl(present, "lobby")
    first = pres["slides"][0]
    ctl(present, "next")
    option = phone.get_by_test_id(f"option-{first['options'][2]['id']}")
    change = phone.get_by_test_id("change-btn")
    # wait for slide 1 itself: the Change button of the previous slide is still on screen until then
    expect(phone.get_by_test_id("question")).to_contain_text(first["text"]["en"], timeout=WAIT)
    # it answered slide 1 before, so /mine brings back the sent view with its Change button
    expect(change).to_be_visible(timeout=WAIT)
    phone.route("**/api/p/*/state*", lambda route: route.abort())
    change.click()
    option.click()
    ctl(present, "next")
    expect(present.get_by_test_id("slide-index")).to_contain_text("2", timeout=WAIT)
    phone.get_by_test_id("send-btn").click()
    expect(phone.get_by_test_id("moved-on")).to_be_visible(timeout=WAIT)
    phone.unroute("**/api/p/*/state*")


def csv_check(page: Page, admin: Admin, pid: int) -> None:
    page.goto(f"{BASE}/admin")
    row = page.get_by_test_id("presentation-row").filter(has_text=TITLE).first
    row.get_by_role("link", name=TITLE, exact=True).click()
    page.get_by_test_id("tab-results").click()
    href = page.get_by_test_id("csv-link").get_attribute("href") or ""
    shot(page, "admin-results")
    res = admin.req.get(BASE + href if href.startswith("/") else href)
    rows = list(csv.reader(io.StringIO(res.body().decode("utf-8-sig"))))  # the export starts with a BOM
    check("CSV header", rows[0] == ["slide", "type", "question_en", "question_rw", "device",
                                    "answer", "hidden", "answered_at"], str(rows[0]))
    devices = {r[4] for r in rows[1:]}
    check("CSV devices are numbered, never tokens", devices == {"d1", "d2", "d3"}, str(devices))
    check("CSV has one row per answer", len(rows) - 1 == 7 * PHONES, str(len(rows) - 1))


def delete_in_ui(page: Page) -> None:
    page.goto(f"{BASE}/admin")
    row = page.get_by_test_id("presentation-row").filter(has_text=TITLE).first
    row.get_by_role("button", name=f"Delete {TITLE}").click()
    page.get_by_test_id("confirm-ok").click()
    expect(page.get_by_test_id("presentation-row").filter(has_text=TITLE)).to_have_count(0,
                                                                                        timeout=WAIT)


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.environ.get("FB_CHANNEL") or None, headless=False, slow_mo=40)
        admin_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        admin_page = watch(admin_ctx.new_page(), "admin")
        admin_page.goto(f"{BASE}/admin")
        admin_page.fill("#pw", PASSWORD)
        admin_page.click("button[type=submit]")
        expect(admin_page.get_by_test_id("new-presentation")).to_be_visible(timeout=WAIT)
        admin = Admin(admin_ctx)
        pres: dict[str, Any] | None = None
        try:
            pres = build(admin_page, admin)
            check("admin builds a 7-slide presentation", len(pres["slides"]) == 7)
            code = pres["code"]
            with admin_ctx.expect_page() as popup:
                admin_page.get_by_test_id("present-btn").click()
            present = watch(popup.value, "present")
            present.set_viewport_size({"width": 1280, "height": 720})
            expect(present.get_by_test_id("present-lobby")).to_be_visible(timeout=WAIT)
            check("presenter lobby shows the code",
                  re.sub(r"\D", "", present.get_by_test_id("join-code").inner_text()) == code)
            check("presenter lobby shows the full address",
                  pres["join_url"].split("://", 1)[-1] in re.sub(
                      r"\s", "", present.locator(".pv-addr").inner_text()))
            phones = []
            for i in range(PHONES):
                ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                          has_touch=True, device_scale_factor=2)
                phones.append(watch(ctx.new_page(), f"phone{i + 1}"))
            phones[0].goto(f"{BASE}/000000")
            step("unknown code shows the home error", lambda: expect(
                phones[0].get_by_test_id("home-error")).to_be_visible(timeout=WAIT))
            check("home page has no input or form",
                  phones[0].locator("input, form").count() == 0)
            shot(phones[0], "phone-home-missing")
            for i, phone in enumerate(phones):
                step(f"phone {i + 1} joins by link", lambda p=phone: join(p, code))
            shot(phones[0], "phone-lobby")
            step("presenter sees 3 joined", lambda: expect(
                present.get_by_test_id("joined-count")).to_contain_text(re.compile(r"\b3\b"),
                                                                        timeout=WAIT))
            shot(present, "present-lobby")
            run_slides(present, phones, admin, pres)
            step("phone sees 'moved on' after a late send", lambda: moved_on(present, phones[0], pres))
            admin.call("PUT", f"/presentations/{pres['id']}", {"status": "closed"})
            step("closing the presentation reaches the phones", lambda: expect(
                phones[1].get_by_test_id("closed")).to_be_visible(timeout=WAIT))
            shot(phones[1], "phone-closed")
            step("CSV export", lambda: csv_check(admin_page, admin, pres["id"]))
            # Stop the presenter's and phones' polling first: a poll landing after the delete
            # gets the designed 404, which Chrome logs as a console error.
            for page in (present, *phones):
                page.close()
            step("admin deletes the presentation", lambda: delete_in_ui(admin_page))
            gone = admin.req.get(f"{BASE}/api/p/{code}").status
            check("deleted code is gone for phones", gone == 404, str(gone))
        finally:
            leftover = admin.find(TITLE)
            if leftover:
                admin.call("DELETE", f"/presentations/{leftover['id']}")
                print(f"cleanup: deleted leftover presentation {leftover['id']}")
            browser.close()
    check("no page errors or console errors", not errors, "; ".join(errors[:5]))
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed; screenshots in {SHOTS}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
