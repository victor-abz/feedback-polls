"""Browser end-to-end run (visible browser) for a self-paced presentation: poll first, then a test.

Usage:
    FB_BASE=http://127.0.0.1:8765 FB_ADMIN_PASSWORD=... python tests/e2e_self_paced.py [tag]

The admin builds a test question in the editor (ticking the correct answer), adds poll and test
slides through the API and sets the pace to self-paced. A phone then works through the poll on its
own, starts the test, skips a question, comes back to it from the finish card, hands the test in and
sees its score. The run checks the hand-in lock, the score after a reload, the admin score spread and
the switch back to live. The presentation is titled "ZZ e2e self ..." and deleted at the end.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Any

import e2e_playwright as e2e
from e2e_playwright import (
    BASE,
    PASSWORD,
    WAIT,
    Admin,
    check,
    errors,
    pair,
    results,
    shot,
    step,
    watch,
)
from playwright.sync_api import Page, expect, sync_playwright

TITLE = e2e.TITLE.replace("ZZ e2e", "ZZ e2e self")
e2e.SHOTS = e2e.SHOTS.parent / f"{e2e.SHOTS.name}-self"

POLL = [
    {"type": "likert", "text": pair("The pace was right for me.")},
    {"type": "open_text", "text": pair("What should we improve?")},
]


def build(page: Page, admin: Admin) -> dict[str, Any]:
    """The first test question in the editor UI, the rest through the API."""
    page.goto(f"{BASE}/admin")
    page.get_by_test_id("new-presentation").click()
    page.get_by_test_id("title-input").fill(TITLE)
    page.get_by_test_id("create-btn").click()
    page.get_by_test_id("add-slide").click()
    page.get_by_test_id("type-single_choice").click()
    page.get_by_test_id("slide-text-en").fill("Which type never escalates?")
    inputs = page.get_by_test_id("option-input")
    for n, label in enumerate(["Complaint", "Feedback"]):
        inputs.nth(n).fill(label)
    ticks = page.get_by_test_id("option-correct")
    ticks.nth(0).check()
    ticks.nth(1).check()  # single choice: ticking the second clears the first
    assert not ticks.nth(0).is_checked(), "single choice kept two correct answers"
    page.get_by_test_id("save-slide").click()
    expect(page.get_by_test_id("save-slide")).to_be_enabled(timeout=WAIT)
    shot(page, "editor-correct")
    found = admin.find(TITLE)
    assert found, "presentation not in the admin list"
    pid = found["id"]
    first = admin.call("GET", f"/presentations/{pid}")["slides"][0]
    feedback = next(o["id"] for o in first["options"] if o["en"] == "Feedback")
    assert first["settings"].get("correct") == feedback, first["settings"]
    for item in POLL:
        admin.call("POST", f"/presentations/{pid}/slides", item)
    admin.call("POST", f"/presentations/{pid}/slides", {
        "type": "multiple_choice", "text": pair("Which files can be attached?"),
        "options": [{"id": "pdf", **pair("PDF")}, {"id": "png", **pair("PNG")},
                    {"id": "exe", **pair("EXE")}],
        "settings": {"correct": ["pdf", "png"]}})
    admin.call("PUT", f"/presentations/{pid}", {"mode": "self"})
    return admin.call("GET", f"/presentations/{pid}")


def where(phone: Page) -> str:
    return phone.locator(".self-where").inner_text()


def save_next(phone: Page, expect_where: str) -> None:
    phone.get_by_test_id("send-btn").click()
    expect(phone.locator(".self-where")).to_have_text(expect_where, timeout=WAIT)


def run_phone(phone: Page, pres: dict[str, Any]) -> None:
    code = pres["code"]
    quiz = [s for s in pres["slides"] if s["settings"].get("correct")]
    single = quiz[0]
    phone.goto(f"{BASE}/{code}")
    step("self-paced phone opens on the first poll question", lambda: expect(
        phone.locator(".self-where")).to_have_text("1 of 6", timeout=WAIT))
    check("no lobby in self-paced mode", phone.get_by_test_id("lobby").count() == 0)
    shot(phone, "phone-poll-1")
    phone.get_by_test_id("rating-4").click()
    step("saving moves to the next poll question", lambda: save_next(phone, "2 of 6"))
    step("back returns to the answered question, shown as sent", lambda: (
        phone.get_by_test_id("self-back").click(),
        expect(phone.locator(".self-where")).to_have_text("1 of 6", timeout=WAIT),
        expect(phone.get_by_test_id("sent")).to_be_visible(),
        expect(phone.get_by_test_id("change-btn")).to_be_visible()))
    phone.get_by_test_id("self-next").click()
    phone.get_by_test_id("text-input").fill("More practice time, please.")
    step("last poll answer leads to the test intro", lambda: (
        phone.get_by_test_id("send-btn").click(),
        expect(phone.get_by_test_id("self-intro")).to_be_visible(timeout=WAIT)))
    shot(phone, "phone-intro")
    phone.get_by_test_id("start-test").click()
    step("start opens test question 1", lambda: expect(
        phone.get_by_test_id(f"option-{single['options'][1]['id']}")).to_be_visible(timeout=WAIT))
    phone.get_by_test_id(f"option-{single['options'][1]['id']}").click()  # Feedback: right
    phone.get_by_test_id("send-btn").click()
    step("test question 2 follows", lambda: expect(
        phone.get_by_test_id("option-pdf")).to_be_visible(timeout=WAIT))
    phone.get_by_test_id("self-next").click()  # skip it
    finish = phone.get_by_test_id("self-finish")
    step("finish card lists the skipped question", lambda: (
        expect(finish).to_be_visible(timeout=WAIT),
        expect(finish.locator(".self-jumps button")).to_have_count(1)))
    shot(phone, "phone-finish-missing")
    finish.locator(".self-jumps button").first.click()
    phone.get_by_test_id("option-pdf").click()  # only PDF: wrong (PNG missing)
    phone.get_by_test_id("send-btn").click()
    step("answering the last test question returns to the finish card", lambda: (
        expect(finish).to_be_visible(timeout=WAIT),
        expect(finish.locator(".self-jumps button")).to_have_count(0)))
    phone.get_by_test_id("finish-test").click()
    step("hand-in shows the score 1 / 2", lambda: expect(
        phone.get_by_test_id("score")).to_have_text(re.compile(r"1\s*/\s*2"), timeout=WAIT))
    check("score list marks one right, one wrong",
          phone.locator(".self-marks li.right").count() == 1
          and phone.locator(".self-marks li.wrong").count() == 1)
    check("score page does not reveal the right answers",
          "PNG" not in phone.get_by_test_id("self-score").inner_text())
    shot(phone, "phone-score")
    phone.get_by_test_id("self-back").click()
    step("a handed-in test question is locked", lambda: (
        expect(phone.get_by_test_id("voting-closed")).to_be_visible(timeout=WAIT),
        expect(phone.get_by_test_id("change-btn")).to_be_hidden()))
    shot(phone, "phone-locked")
    phone.reload()
    step("after a reload the test stays handed in", lambda: (
        expect(phone.locator(".self-where")).to_be_visible(timeout=WAIT),
        phone.goto(f"{BASE}/{code}"),
        expect(phone.locator(".self-where")).to_have_text("5 of 6", timeout=WAIT),
        expect(phone.get_by_test_id("voting-closed")).to_be_visible()))
    phone.get_by_test_id("self-next").click()
    step("the end step shows the saved score", lambda: expect(
        phone.get_by_test_id("score")).to_have_text(re.compile(r"1\s*/\s*2"), timeout=WAIT))


def main() -> int:
    e2e.SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.environ.get("FB_CHANNEL") or None, headless=False, slow_mo=60)
        admin_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        admin_page = watch(admin_ctx.new_page(), "admin")
        admin_page.goto(f"{BASE}/admin")
        admin_page.fill("#pw", PASSWORD)
        admin_page.click("button[type=submit]")
        expect(admin_page.get_by_test_id("new-presentation")).to_be_visible(timeout=WAIT)
        admin = Admin(admin_ctx)
        try:
            pres = build(admin_page, admin)
            check("admin builds 4 slides, 2 with answer keys",
                  len(pres["slides"]) == 4
                  and sum(1 for s in pres["slides"] if s["settings"].get("correct")) == 2)
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                      has_touch=True, device_scale_factor=2)
            phone = watch(ctx.new_page(), "phone")
            run_phone(phone, pres)
            scores = admin.call("GET", f"/presentations/{pres['id']}/scores")
            check("admin sees the score spread without device ids",
                  "device" not in str(scores) and "1" in str(scores), str(scores)[:120])
            late = phone.request.post(
                f"{BASE}/api/p/{pres['code']}/respond",
                data={"device": "x" * 22, "slide_id": pres["slides"][0]["id"], "value": "x"},
                headers={"Origin": BASE})
            check("respond endpoint answers (no crash)", late.status < 500, str(late.status))
            admin.call("PUT", f"/presentations/{pres['id']}", {"mode": "live"})
            step("switching back to live shows the lobby", lambda: expect(
                phone.get_by_test_id("lobby")).to_be_visible(timeout=WAIT))
            shot(phone, "phone-live-lobby")
            phone.close()
        finally:
            leftover = admin.find(TITLE)
            if leftover:
                admin.call("DELETE", f"/presentations/{leftover['id']}")
                print(f"cleanup: deleted presentation {leftover['id']}")
            browser.close()
    check("no page errors or console errors", not errors, "; ".join(errors[:5]))
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed; screenshots in {e2e.SHOTS}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
