"""Results per slide type, word-cloud normalisation, and the CSV export."""

from __future__ import annotations

import csv
import io
from typing import Any

from fastapi.testclient import TestClient

from app import db
from app.results import OPEN_TEXT_ITEMS, compute
from app.slides import default_settings
from tests.conftest import add_slide, control, create, new_id, respond


def slide(kind: str, **settings: Any) -> dict[str, Any]:
    options = [{"id": "a", "en": "A", "rw": "Aa"}, {"id": "b", "en": "B", "rw": ""}]
    return {"type": kind, "options": options if "choice" in kind else [],
            "settings": {**default_settings(kind), **settings}}


def rows(*values: Any, hidden: tuple[int, ...] = ()) -> list[dict[str, Any]]:
    return [{"id": i + 1, "value": db.dumps(v), "hidden": int(i in hidden),
             "updated_at": f"2026-01-01T00:00:{i:02d}Z"} for i, v in enumerate(values)]


def test_choice_results() -> None:
    single = compute(slide("single_choice"), rows("a", "b", "a", "gone"))
    assert single == {"n": 4, "options": [{"id": "a", "en": "A", "rw": "Aa", "count": 2},
                                          {"id": "b", "en": "B", "rw": "", "count": 1}]}
    multi = compute(slide("multiple_choice"), rows(["a", "b"], ["b"]))
    assert [o["count"] for o in multi["options"]] == [1, 2] and multi["n"] == 2
    assert compute(slide("single_choice"), [])["options"][0]["count"] == 0


def test_scale_results() -> None:
    likert = compute(slide("likert"), rows(1, 4, 5, 5))
    assert likert == {"n": 4, "counts": [1, 0, 0, 1, 2], "mean": 3.8, "agree_pct": 75}
    assert compute(slide("likert"), rows(3, 3, 4)) == \
        {"n": 3, "counts": [0, 0, 2, 1, 0], "mean": 3.3, "agree_pct": 33}
    assert compute(slide("likert"), []) == \
        {"n": 0, "counts": [0] * 5, "mean": None, "agree_pct": None}
    assert compute(slide("star_rating"), rows(5, 4)) == \
        {"n": 2, "counts": [0, 0, 0, 1, 1], "mean": 4.5}
    scale = compute(slide("scale_10"), rows(0, 10, 7))
    assert scale["counts"] == [1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 1] and scale["mean"] == 5.7
    assert compute(slide("scale_10"), [])["mean"] is None


def test_rounding_is_half_up() -> None:
    # round() would give 12, 62, 3.2 and 2.2 here (banker's rounding, binary floats).
    assert compute(slide("likert"), rows(4, 1, 1, 1, 1, 1, 1, 1))["agree_pct"] == 13
    out = compute(slide("likert"), rows(4, 4, 4, 4, 4, 1, 1, 1))
    assert out["agree_pct"] == 63 and out["mean"] == 2.9
    assert compute(slide("likert"), rows(3, 3, 3, 4))["mean"] == 3.3
    assert compute(slide("star_rating"), rows(2, 2, 2, 3))["mean"] == 2.3
    assert compute(slide("scale_10"), rows(0, 1))["mean"] == 0.5
    assert compute(slide("likert"), rows(1, 2, 2))["agree_pct"] == 0
    assert compute(slide("likert"), rows(5, 5, 4))["agree_pct"] == 100


def test_word_cloud_results() -> None:
    out = compute(slide("word_cloud", hidden_words=["bad"]),
                  rows(["Great", "Team  work"], ["great!", "BAD"], ["team work", "fun"]))
    assert out == {"n": 3, "words": [{"text": "great", "count": 2},
                                     {"text": "team work", "count": 2},
                                     {"text": "fun", "count": 1}], "hidden": ["bad"]}
    many = compute(slide("word_cloud"), rows([f"w{i:03d}" for i in range(5)] * 1,
                                             *[[f"x{i:03d}"] for i in range(100)]))
    assert len(many["words"]) == 80 and many["words"][0]["text"] == "w000"


def test_open_text_results_newest_first() -> None:
    out = compute(slide("open_text"), rows("first", "second", "third", hidden=(1,)))
    assert [item["text"] for item in out["items"]] == ["third", "second", "first"]
    assert [item["hidden"] for item in out["items"]] == [False, True, False]
    assert out["n"] == 3 and out["items"][0] == {"id": 3, "text": "third", "hidden": False,
                                                 "at": "2026-01-01T00:00:02Z"}


def test_open_text_keeps_the_newest_items() -> None:
    many = [{"id": i + 1, "value": db.dumps(f"t{i}"), "hidden": 0,
             "updated_at": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z"}
            for i in range(OPEN_TEXT_ITEMS + 5)]
    out = compute(slide("open_text"), many)
    assert out["n"] == OPEN_TEXT_ITEMS + 5 and len(out["items"]) == OPEN_TEXT_ITEMS == 300
    assert out["items"][0]["text"] == f"t{OPEN_TEXT_ITEMS + 4}" and out["items"][-1]["text"] == "t5"


def test_answers_are_normalised(admin: TestClient) -> None:
    made = create(admin)
    pid, code = made["id"], made["code"]
    cloud = add_slide(admin, pid, "word_cloud", settings={"max_words": 2})
    control(admin, pid, slide_id=cloud["id"])
    good = [["  Big   idea "], ["big idea", "BIG IDEA!", ""], ["Café", "café"]]
    for value in good:
        assert respond(admin, code, cloud["id"], value).status_code == 200, value
    bad = [[], [""], ["a", "b", "c"], ["x" * 26], ["?!"], "word", [1], ["w"] * 21]
    for value in bad:
        assert respond(admin, code, cloud["id"], value).status_code == 422, value
    words = control(admin, pid)["slide"]["results"]["words"]
    assert words == [{"text": "big idea", "count": 2}, {"text": "café", "count": 1}]

    text = add_slide(admin, pid, "open_text", settings={"max_length": 20})
    control(admin, pid, slide_id=text["id"])
    assert respond(admin, code, text["id"], "  line one\r\nline two  ").status_code == 200
    assert respond(admin, code, text["id"], "x" * 21).status_code == 422
    assert respond(admin, code, text["id"], "   ").status_code == 422
    assert control(admin, pid)["slide"]["results"]["items"][0]["text"] == "line one\nline two"

    multi = add_slide(admin, pid, "multiple_choice", settings={"max_choices": 2})
    a, b, c = (o["id"] for o in multi["options"])
    control(admin, pid, slide_id=multi["id"])
    device = new_id()
    assert respond(admin, code, multi["id"], [c, a], device=device).status_code == 200
    mine = admin.get(f"/api/p/{code}/mine", params={"d": device, "slide": multi["id"]}).json()
    assert mine == {"value": [a, c]}
    for value in ([a, b, c], [], [a, a], ["nope"], a):
        assert respond(admin, code, multi["id"], value).status_code == 422, value

    single = add_slide(admin, pid, "single_choice")
    control(admin, pid, slide_id=single["id"])
    assert respond(admin, code, single["id"], single["options"][1]["id"]).status_code == 200
    for value in ([single["options"][0]["id"]], "nope", 1):
        assert respond(admin, code, single["id"], value).status_code == 422, value


def read_csv(admin: TestClient, pid: int) -> list[list[str]]:
    res = admin.get(f"/admin/presentations/{pid}/responses.csv")
    assert res.status_code == 200
    assert res.content.startswith("﻿".encode("utf-8"))
    return list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))


def test_csv_export(admin: TestClient) -> None:
    made = create(admin, languages=["rw", "en"])
    pid, code = made["id"], made["code"]
    choice = add_slide(admin, pid, "single_choice", text={"en": "=Pick one", "rw": "Hitamo"})
    text = add_slide(admin, pid, "open_text")
    first, second = new_id(), new_id()
    control(admin, pid, slide_id=text["id"])
    respond(admin, code, text["id"], "=SUM(A1:A3)", device=first)
    respond(admin, code, text["id"], "+fine", device=second)
    control(admin, pid, slide_id=choice["id"])
    respond(admin, code, choice["id"], choice["options"][1]["id"], device=second)
    respond(admin, code, choice["id"], choice["options"][2]["id"], device=first)
    hidden = control(admin, pid, slide_id=text["id"])["slide"]["results"]["items"][0]["id"]
    admin.post(f"/admin/api/responses/{hidden}/hide", json={"hidden": True})

    res = admin.get(f"/admin/presentations/{pid}/responses.csv")
    assert res.headers["content-type"].startswith("text/csv")
    assert res.headers["content-disposition"] == \
        f'attachment; filename="feedback-{code}-responses.csv"'
    assert res.headers["cache-control"] == "no-store"
    table = read_csv(admin, pid)
    assert table[0] == ["slide", "type", "question_en", "question_rw", "device", "answer",
                        "hidden", "answered_at"]
    body = [row[:7] for row in table[1:]]
    assert body == [
        ["1", "single_choice", "'=Pick one", "Hitamo", "d2", "Ubururu", "no"],
        ["1", "single_choice", "'=Pick one", "Hitamo", "d1", "Icyatsi", "no"],
        ["2", "open_text", "Question open_text", "", "d1", "'=SUM(A1:A3)", "no"],
        ["2", "open_text", "Question open_text", "", "d2", "'+fine", "yes"]]
    assert all(row[7].endswith("Z") for row in table[1:])
    assert first not in res.text and second not in res.text
    alias = admin.get(f"/admin/api/presentations/{pid}/responses.csv")
    assert alias.status_code == 200 and alias.content == res.content
    assert admin.get("/admin/presentations/999/responses.csv").status_code == 404


def test_csv_word_cloud_and_scales(admin: TestClient) -> None:
    made = create(admin)
    pid, code = made["id"], made["code"]
    cloud = add_slide(admin, pid, "word_cloud")
    control(admin, pid, slide_id=cloud["id"])
    respond(admin, code, cloud["id"], ["-minus", "plain"])
    scale = add_slide(admin, pid, "scale_10")
    control(admin, pid, slide_id=scale["id"])
    respond(admin, code, scale["id"], 0)
    table = read_csv(admin, pid)
    assert [row[5] for row in table[1:]] == ["'-minus; plain", "0"]
    empty = create(admin, "Empty")
    assert read_csv(admin, empty["id"]) == [table[0]]
