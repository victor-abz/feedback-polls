"""Self-paced mode: every slide on the phone, any slide answerable, a test marked on hand-in."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import add_slide, create, new_id, respond, state


def self_paced(admin: TestClient) -> tuple[int, str]:
    made = create(admin)
    res = admin.put(f"/admin/api/presentations/{made['id']}", json={"mode": "self"})
    assert res.status_code == 200, res.text
    assert res.json()["mode"] == "self"
    return made["id"], made["code"]


def ids(slide: dict[str, Any]) -> list[str]:
    return [o["id"] for o in slide["options"]]


def quiz_single(admin: TestClient, pid: int, pick: int = 1) -> dict[str, Any]:
    made = add_slide(admin, pid, "single_choice")
    res = admin.put(f"/admin/api/slides/{made['id']}",
                    json={"settings": {"correct": ids(made)[pick]}})
    assert res.status_code == 200, res.text
    return res.json()


def submit(client: TestClient, code: str, device: str) -> Any:
    return client.post(f"/api/p/{code}/submit", json={"device": device})


def test_mode_defaults_to_live_and_is_checked(admin: TestClient) -> None:
    made = create(admin)
    assert made["mode"] == "live"
    res = admin.put(f"/admin/api/presentations/{made['id']}", json={"mode": "solo"})
    assert res.status_code == 422


def test_answer_key_is_checked_and_never_sent_to_phones(admin: TestClient,
                                                        phone: TestClient) -> None:
    pid, code = self_paced(admin)
    one = add_slide(admin, pid, "single_choice")
    many = add_slide(admin, pid, "multiple_choice")
    url = "/admin/api/slides/{}"
    assert admin.put(url.format(one["id"]), json={"settings": {"correct": "nope"}}
                     ).status_code == 422
    assert admin.put(url.format(many["id"]), json={"settings": {"correct": "x"}}
                     ).status_code == 422
    dup = [ids(many)[0], ids(many)[0]]
    assert admin.put(url.format(many["id"]), json={"settings": {"correct": dup}}
                     ).status_code == 422
    saved = admin.put(url.format(many["id"]),
                      json={"settings": {"correct": [ids(many)[2], ids(many)[0]]}}).json()
    assert saved["settings"]["correct"] == [ids(many)[0], ids(many)[2]]
    # Removing an option drops it from the key; clearing the key makes it a poll question.
    trimmed = admin.put(url.format(many["id"]), json={"options": many["options"][:2]}).json()
    assert trimmed["settings"]["correct"] == [ids(many)[0]]
    cleared = admin.put(url.format(many["id"]), json={"settings": {"correct": None}}).json()
    assert "correct" not in cleared["settings"]
    admin.put(url.format(one["id"]), json={"settings": {"correct": ids(one)[1]}})

    view = state(phone, code)
    assert view["mode"] == "self" and view["slide"] is None
    assert [s["id"] for s in view["slides"]] == [one["id"], many["id"]]
    assert [s["quiz"] for s in view["slides"]] == [True, False]
    assert "correct" not in str(view)


def test_any_slide_takes_answers_in_self_mode_only(admin: TestClient, phone: TestClient) -> None:
    pid, code = self_paced(admin)
    first = add_slide(admin, pid, "likert")
    second = add_slide(admin, pid, "star_rating")
    device = new_id()
    assert respond(phone, code, second["id"], 4, device=device).status_code == 200
    assert respond(phone, code, first["id"], 2, device=device).status_code == 200
    mine = phone.get(f"/api/p/{code}/answers", params={"d": device}).json()
    assert mine == {"answers": {str(first["id"]): 2, str(second["id"]): 4},
                    "submitted": False, "score": None}

    admin.put(f"/admin/api/presentations/{pid}", json={"mode": "live"})
    assert respond(phone, code, first["id"], 3, device=device).json() == {"detail": "not_current"}
    assert phone.get(f"/api/p/{code}/answers", params={"d": device}).status_code == 409


def test_hand_in_marks_and_locks_the_test(admin: TestClient, phone: TestClient) -> None:
    pid, code = self_paced(admin)
    poll = add_slide(admin, pid, "likert")
    q1 = quiz_single(admin, pid, pick=1)
    many = add_slide(admin, pid, "multiple_choice")
    q2 = admin.put(f"/admin/api/slides/{many['id']}",
                   json={"settings": {"correct": ids(many)[:2]}}).json()
    device = new_id()
    respond(phone, code, poll["id"], 5, device=device)
    respond(phone, code, q1["id"], ids(q1)[1], device=device)
    respond(phone, code, q2["id"], [ids(q2)[0]], device=device)

    result = submit(phone, code, device).json()
    assert result["correct"] == 1 and result["total"] == 2
    assert [(i["slide_id"], i["right"]) for i in result["items"]] == [(q1["id"], True),
                                                                    (q2["id"], False)]
    assert submit(phone, code, device).json() == result
    # Test answers lock after hand-in; poll answers can still change.
    assert respond(phone, code, q2["id"], ids(q2)[:2], device=device).json() == {
        "detail": "submitted"}
    assert respond(phone, code, poll["id"], 4, device=device).status_code == 200
    back = phone.get(f"/api/p/{code}/answers", params={"d": device}).json()
    assert back["submitted"] is True and back["score"] == result

    other = new_id()
    respond(phone, code, q1["id"], ids(q1)[0], device=other)
    submit(phone, code, other)
    scores = admin.get(f"/admin/api/presentations/{pid}/scores").json()
    assert scores == {"total": 2, "submitted": 2, "spread": [1, 1, 0], "average": 0.5}
    assert device not in str(scores)

    # A corrected key re-marks every hand-in.
    admin.put(f"/admin/api/slides/{q1['id']}", json={"settings": {"correct": ids(q1)[0]}})
    assert admin.get(f"/admin/api/presentations/{pid}/scores").json()["spread"] == [1, 1, 0]

    admin.post(f"/admin/api/slides/{q1['id']}/reset")
    assert admin.get(f"/admin/api/presentations/{pid}/scores").json()["submitted"] == 0
    assert respond(phone, code, q2["id"], ids(q2)[:2], device=device).status_code == 200


def test_submit_rules(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    device = new_id()
    assert submit(phone, made["code"], device).status_code == 409
    pid, code = self_paced(admin)
    assert submit(phone, code, "not-a-uuid").status_code == 422
    admin.put(f"/admin/api/presentations/{pid}", json={"status": "closed"})
    assert submit(phone, code, device).json() == {"detail": "closed"}
    closed = state(phone, code)
    assert closed["status"] == "closed" and "slides" not in closed


def test_duplicate_keeps_mode_and_key(admin: TestClient) -> None:
    pid, _ = self_paced(admin)
    q = quiz_single(admin, pid)
    copy = admin.post(f"/admin/api/presentations/{pid}/duplicate").json()
    assert copy["mode"] == "self"
    assert copy["slides"][0]["settings"]["correct"] == q["settings"]["correct"]
