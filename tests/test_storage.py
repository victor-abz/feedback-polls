"""Stored ids are never reused; word-cloud answers skip punctuation-only boxes."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db
from app.slides import Invalid, clean_answer
from tests.conftest import add_slide, control, create, respond


def test_a_deleted_slide_id_is_not_reused(admin: TestClient) -> None:
    made = create(admin)
    add_slide(admin, made["id"], "star_rating")
    newest = add_slide(admin, made["id"], "star_rating")
    assert admin.delete(f"/admin/api/slides/{newest['id']}").status_code == 204
    again = add_slide(admin, made["id"], "star_rating")
    assert again["id"] != newest["id"] and again["id"] > newest["id"]


def test_a_deleted_presentation_id_is_not_reused(admin: TestClient) -> None:
    create(admin, "First")
    newest = create(admin, "Second")
    assert admin.delete(f"/admin/api/presentations/{newest['id']}").status_code == 204
    again = create(admin, "Third")
    assert again["id"] != newest["id"] and again["id"] > newest["id"]


def word_slide(max_words: int = 3) -> dict[str, Any]:
    return {"type": "word_cloud", "settings": {"max_words": max_words, "hidden_words": []}}


@pytest.mark.parametrize("value, stored", [
    (["AI", "-"], ["AI"]),
    (["AI", "..."], ["AI"]),
    (["...", "AI", " "], ["AI"]),
    (["AI", "-" * 30], ["AI"]),
    (["a", "b", "c", "!"], ["a", "b", "c"]),
])
def test_punctuation_only_boxes_are_skipped(value: list[str], stored: list[str]) -> None:
    assert clean_answer(word_slide(), value) == stored


@pytest.mark.parametrize("value", [["-", "..."], ["", " "], [], ["a", "b", "c", "d"]])
def test_a_word_cloud_answer_needs_a_real_word(value: list[str]) -> None:
    with pytest.raises(Invalid):
        clean_answer(word_slide(), value)


def test_a_punctuation_box_is_dropped_from_the_stored_answer(admin: TestClient,
                                                            phone: TestClient) -> None:
    made = create(admin)
    slide = add_slide(admin, made["id"], "word_cloud")
    control(admin, made["id"], slide_id=slide["id"])
    assert respond(phone, made["code"], slide["id"], ["AI", "-"]).status_code == 200
    assert respond(phone, made["code"], slide["id"], ["-", "..."]).status_code == 422
    with db.reading() as conn:
        rows = conn.execute("SELECT value FROM responses WHERE slide_id = ?",
                            (slide["id"],)).fetchall()
    assert [row[0] for row in rows] == ['["AI"]']
