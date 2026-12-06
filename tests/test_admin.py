"""Admin API: auth guard, presentations, slides, control, live view and moderation."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import OPTIONS, add_slide, control, create, new_id, respond, state


def api(path: str) -> str:
    return f"/admin/api{path}"


ADMIN_CALLS = [("get", "/meta"), ("get", "/presentations"), ("post", "/presentations"),
               ("get", "/presentations/1"), ("put", "/presentations/1"),
               ("delete", "/presentations/1"), ("post", "/presentations/1/duplicate"),
               ("post", "/presentations/1/reset"), ("post", "/presentations/1/slides"),
               ("put", "/slides/1"), ("delete", "/slides/1"), ("post", "/slides/1/move"),
               ("post", "/slides/1/reset"), ("post", "/presentations/1/control"),
               ("get", "/presentations/1/live"), ("get", "/presentations/1/results"),
               ("post", "/responses/1/hide"), ("post", "/slides/1/hidden-words"),
               ("get", "/presentations/1/responses.csv")]


@pytest.mark.parametrize(("method", "path"), ADMIN_CALLS)
def test_admin_api_needs_login(client: TestClient, method: str, path: str) -> None:
    res = client.request(method.upper(), api(path), json={})
    assert res.status_code == 401 and res.json() == {"detail": "unauthorized"}
    assert res.headers["cache-control"] == "no-store"


def test_csv_needs_login(client: TestClient) -> None:
    res = client.get("/admin/presentations/1/responses.csv")
    assert res.status_code == 401


def test_forged_cookie_is_refused(client: TestClient) -> None:
    client.cookies.set("fb_admin", "1999999999.deadbeef")
    assert client.get(api("/presentations")).status_code == 401


def test_cross_site_writes_are_refused(admin: TestClient) -> None:
    for origin in ("https://elsewhere.example", "http://testserver.evil.example",
                   "http://testserver:8080", "null"):
        res = admin.post(api("/presentations"), json={"title": "x"}, headers={"origin": origin})
        assert res.status_code == 403 and res.json() == {"detail": "cross_site"}, origin
    evil = {"origin": "https://elsewhere.example"}
    assert admin.get(api("/presentations"), headers=evil).status_code == 200
    same = admin.post(api("/presentations"), json={"title": "x"},
                      headers={"origin": "http://testserver"})
    assert same.status_code == 201


def test_writes_without_origin_need_sec_fetch_site(admin: TestClient) -> None:
    pid = create(admin)["id"]
    del admin.headers["origin"]
    res = admin.post(api("/presentations"), json={"title": "x"})
    assert res.status_code == 403 and res.json() == {"detail": "cross_site"}
    res = admin.delete(api(f"/presentations/{pid}"))
    assert res.status_code == 403 and res.json() == {"detail": "cross_site"}
    for site, status in (("same-origin", 201), ("same-site", 403), ("cross-site", 403),
                         ("none", 403)):
        res = admin.post(api("/presentations"), json={"title": "x"},
                         headers={"sec-fetch-site": site})
        assert res.status_code == status, site
    assert admin.get(api(f"/presentations/{pid}")).status_code == 200


@pytest.mark.parametrize(("method", "path"), [c for c in ADMIN_CALLS if c[0] != "get"])
def test_every_admin_write_checks_origin(admin: TestClient, method: str, path: str) -> None:
    del admin.headers["origin"]
    res = admin.request(method.upper(), api(path), json={})
    assert res.status_code == 403 and res.json() == {"detail": "cross_site"}


def test_meta(admin: TestClient) -> None:
    meta = admin.get(api("/meta")).json()
    assert [t["type"] for t in meta["types"]] == [
        "single_choice", "multiple_choice", "word_cloud", "open_text", "likert", "star_rating",
        "scale_10"]
    assert meta["limits"]["options_max"] == 12 and meta["limits"]["slides"] == 100
    assert meta["public_url"] == "http://testserver"


def test_create_read_list(admin: TestClient) -> None:
    made = create(admin, "  Morning round ")
    assert made["title"] == "Morning round"
    assert made["languages"] == ["en", "rw"] and made["accent"] == "" and made["status"] == "open"
    assert made["current_slide_id"] is None and made["results_visible"] is True
    assert made["slides"] == [] and len(made["code"]) == 6 and made["code"][0] != "0"
    assert made["join_url"] == f"http://testserver/{made['code']}"
    assert admin.get(api(f"/presentations/{made['id']}")).json() == made
    second = create(admin, "Later", languages="en")
    assert second["languages"] == ["en"] and second["code"] != made["code"]
    add_slide(admin, made["id"], "likert")
    listing = admin.get(api("/presentations")).json()
    assert [row["id"] for row in listing] == [second["id"], made["id"]]
    assert listing[1]["slides"] == 1 and listing[1]["responses"] == 0
    assert set(listing[0]) == {"id", "code", "title", "status", "created_at", "updated_at",
                               "slides", "responses"}


@pytest.mark.parametrize(("payload", "code"), [
    ({}, "invalid_title"), ({"title": "  "}, "invalid_title"), ({"title": "x" * 201}, "invalid_title"),
    ({"title": 5}, "invalid_title"), ({"title": "ok", "languages": ["fr"]}, "invalid_languages"),
    ({"title": "ok", "languages": ["en", "en"]}, "invalid_languages"),
    ({"title": "ok", "accent": "red"}, "invalid_accent"),
    ({"title": "ok", "accent": "#12345"}, "invalid_accent")])
def test_create_validation(admin: TestClient, payload: dict[str, Any], code: str) -> None:
    res = admin.post(api("/presentations"), json=payload)
    assert res.status_code == 422 and res.json() == {"detail": code}


def test_bodies_must_be_objects(admin: TestClient) -> None:
    for path in ("/presentations", "/presentations/1/control"):
        res = admin.post(api(path), json=[1, 2])
        assert res.status_code in (404, 422)
    assert admin.post(api("/presentations"), json="x").json() == {"detail": "invalid"}


def test_update_presentation(admin: TestClient) -> None:
    made = create(admin)
    url = api(f"/presentations/{made['id']}")
    out = admin.put(url, json={"title": "New", "languages": ["rw"], "accent": "#00AA55",
                               "status": "closed"}).json()
    assert (out["title"], out["languages"], out["accent"], out["status"]) == \
        ("New", ["rw"], "#00aa55", "closed")
    assert out["v"] == made["v"] + 1
    assert admin.put(url, json={"title": "New"}).json()["v"] == out["v"]
    assert admin.put(url, json={"status": "paused"}).json() == {"detail": "invalid_status"}
    assert admin.put(api("/presentations/999"), json={}).status_code == 404


def test_delete_presentation_cascades(admin: TestClient) -> None:
    made = create(admin)
    slide = add_slide(admin, made["id"], "likert")
    control(admin, made["id"], slide_id=slide["id"])
    respond(admin, made["code"], slide["id"], 4)
    assert admin.delete(api(f"/presentations/{made['id']}")).status_code == 204
    assert admin.get(api(f"/presentations/{made['id']}")).json() == {"detail": "not_found"}
    assert admin.put(api(f"/slides/{slide['id']}"), json={}).status_code == 404
    assert admin.delete(api(f"/presentations/{made['id']}")).status_code == 404


def test_duplicate(admin: TestClient) -> None:
    made = create(admin, "x" * 200, accent="#112233", languages=["rw", "en"])
    first = add_slide(admin, made["id"], "single_choice")
    add_slide(admin, made["id"], "word_cloud", settings={"max_words": 1})
    control(admin, made["id"], slide_id=first["id"], voting_open=False, results_visible=False)
    respond(admin, made["code"], first["id"], first["options"][0]["id"])
    res = admin.post(api(f"/presentations/{made['id']}/duplicate"))
    assert res.status_code == 201
    copy = res.json()
    assert copy["title"] == "x" * 193 + " (copy)" and len(copy["title"]) == 200
    assert copy["code"] != made["code"] and copy["status"] == "open"
    assert copy["accent"] == "#112233" and copy["languages"] == ["rw", "en"]
    assert copy["results_visible"] is False and copy["current_slide_id"] is None
    assert [s["type"] for s in copy["slides"]] == ["single_choice", "word_cloud"]
    assert all(s["voting_open"] and s["responses"] == 0 for s in copy["slides"])
    assert copy["slides"][0]["options"] == first["options"]
    assert copy["slides"][1]["settings"]["max_words"] == 1
    assert {s["id"] for s in copy["slides"]}.isdisjoint({first["id"]})


def test_reset_presentation(admin: TestClient) -> None:
    made = create(admin)
    slide = add_slide(admin, made["id"], "likert")
    control(admin, made["id"], slide_id=slide["id"])
    respond(admin, made["code"], slide["id"], 2)
    control(admin, made["id"], voting_open=False)
    out = admin.post(api(f"/presentations/{made['id']}/reset")).json()
    assert out["current_slide_id"] is None
    assert out["slides"][0]["responses"] == 0 and out["slides"][0]["voting_open"] is True


def test_slide_create_defaults_and_validation(admin: TestClient) -> None:
    pid = create(admin)["id"]
    url = api(f"/presentations/{pid}/slides")
    cloud = add_slide(admin, pid, "word_cloud")
    assert cloud["position"] == 1 and cloud["options"] == [] and cloud["responses"] == 0
    assert cloud["settings"] == {"max_words": 3, "hidden_words": []}
    text = add_slide(admin, pid, "open_text", options=OPTIONS)
    assert text["options"] == [] and text["settings"] == {"max_length": 280}
    scale = add_slide(admin, pid, "scale_10", settings={"low_label": {"en": "Low"}})
    assert scale["settings"]["low_label"] == {"en": "Low", "rw": ""}
    multi = add_slide(admin, pid, "multiple_choice", settings={"max_choices": 2})
    assert multi["settings"] == {"max_choices": 2}
    assert [o["en"] for o in multi["options"]] == ["Red", "Blue", "Green"]
    assert len({o["id"] for o in multi["options"]}) == 3
    bad = [({"type": "poll"}, "invalid_type"),
           ({"type": "likert", "text": {"en": ""}}, "invalid_text"),
           ({"type": "likert", "text": {"en": "x" * 301}}, "invalid_text"),
           ({"type": "likert", "text": {"en": "ok"}, "help": {"en": "x" * 301}}, "invalid_help"),
           ({"type": "single_choice", "text": {"en": "ok"}, "options": OPTIONS[:1]},
            "invalid_options"),
           ({"type": "single_choice", "text": {"en": "ok"}, "options": [{"en": ""}] * 2},
            "invalid_options"),
           ({"type": "single_choice", "text": {"en": "ok"},
             "options": [{"id": "a", "en": "A"}, {"id": "a", "en": "B"}]}, "invalid_options"),
           ({"type": "word_cloud", "text": {"en": "ok"}, "settings": {"max_words": 6}},
            "invalid_settings"),
           ({"type": "open_text", "text": {"en": "ok"}, "settings": {"max_length": 10}},
            "invalid_settings"),
           ({"type": "multiple_choice", "text": {"en": "ok"}, "options": OPTIONS,
             "settings": {"max_choices": 0}}, "invalid_settings")]
    for payload, code in bad:
        res = admin.post(url, json=payload)
        assert res.status_code == 422 and res.json() == {"detail": code}, payload
    assert admin.post(api("/presentations/999/slides"), json={"type": "likert"}).status_code == 404


def test_slide_limit(admin: TestClient) -> None:
    pid = create(admin)["id"]
    for _ in range(100):
        add_slide(admin, pid, "likert")
    res = admin.post(api(f"/presentations/{pid}/slides"),
                     json={"type": "likert", "text": {"en": "one more"}})
    assert res.status_code == 422 and res.json() == {"detail": "too_many_slides"}


def test_slide_update(admin: TestClient) -> None:
    made = create(admin)
    slide = add_slide(admin, made["id"], "single_choice")
    url = api(f"/slides/{slide['id']}")
    keep = slide["options"][1]
    out = admin.put(url, json={"help": {"rw": "Hitamo"},
                               "options": [keep, {"en": "Purple", "rw": ""}]}).json()
    assert out["text"] == slide["text"] and out["help"] == {"en": "", "rw": "Hitamo"}
    assert out["options"][0] == keep and out["options"][1]["en"] == "Purple"
    res = admin.put(url, json={"type": "likert"})
    assert res.status_code == 409 and res.json() == {"detail": "type_locked"}
    assert admin.put(url, json={"type": "single_choice"}).status_code == 200
    v = admin.get(api(f"/presentations/{made['id']}")).json()["v"]
    admin.put(url, json={"text": slide["text"]})
    assert admin.get(api(f"/presentations/{made['id']}")).json()["v"] == v
    assert admin.put(api("/slides/999"), json={}).json() == {"detail": "not_found"}


def test_delete_and_move_slides(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    pid = made["id"]
    ids = [add_slide(admin, pid, "likert")["id"] for _ in range(3)]
    order = lambda out: [s["id"] for s in out["slides"]]  # noqa: E731
    out = admin.post(api(f"/slides/{ids[2]}/move"), json={"dir": "up"}).json()
    assert order(out) == [ids[0], ids[2], ids[1]]
    assert [s["position"] for s in out["slides"]] == [1, 2, 3]
    v = out["v"]
    edge = admin.post(api(f"/slides/{ids[0]}/move"), json={"dir": "up"}).json()
    assert order(edge) == order(out) and edge["v"] == v
    res = admin.post(api(f"/slides/{ids[0]}/move"), json={"dir": "left"})
    assert res.status_code == 422 and res.json() == {"detail": "invalid_dir"}
    control(admin, pid, slide_id=ids[2])
    assert state(phone, made["code"])["slide"]["index"] == 2
    assert admin.delete(api(f"/slides/{ids[2]}")).status_code == 204
    after = admin.get(api(f"/presentations/{pid}")).json()
    assert order(after) == [ids[0], ids[1]] and [s["position"] for s in after["slides"]] == [1, 2]
    assert after["current_slide_id"] is None
    assert state(phone, made["code"])["slide"] is None
    assert admin.delete(api(f"/slides/{ids[2]}")).status_code == 404


def test_reset_slide(admin: TestClient) -> None:
    made = create(admin)
    one = add_slide(admin, made["id"], "likert")
    two = add_slide(admin, made["id"], "likert")
    for sid in (one["id"], two["id"]):
        control(admin, made["id"], slide_id=sid)
        respond(admin, made["code"], sid, 5)
    out = admin.post(api(f"/slides/{one['id']}/reset")).json()
    assert out["id"] == one["id"] and out["responses"] == 0
    counts = [s["responses"] for s in admin.get(api(f"/presentations/{made['id']}")).json()["slides"]]
    assert counts == [0, 1]


def test_control_and_live(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    pid = made["id"]
    one = add_slide(admin, pid, "single_choice")
    two = add_slide(admin, pid, "open_text")
    live = admin.get(api(f"/presentations/{pid}/live")).json()
    assert live["slide"] is None and live["index"] is None and live["total"] == 2
    assert live["present"] == 0 and live["join_url"] == made["join_url"]
    assert [item["id"] for item in live["outline"]] == [one["id"], two["id"]]
    out = control(admin, pid, slide_id=one["id"], results_visible=False)
    assert out["current_slide_id"] == one["id"] and out["index"] == 1
    assert out["results_visible"] is False and out["v"] == live["v"] + 1
    assert out["slide"]["results"] == {"n": 0, "options": [
        {"id": o["id"], "en": o["en"], "rw": o["rw"], "count": 0} for o in one["options"]]}
    closed = control(admin, pid, voting_open=False)
    assert closed["slide"]["voting_open"] is False
    assert state(phone, made["code"])["slide"]["voting_open"] is False
    same = control(admin, pid, voting_open=False, slide_id=one["id"])
    assert same["v"] == closed["v"]
    lobby = control(admin, pid, slide_id=None, voting_open=True)
    assert lobby["slide"] is None and lobby["v"] == closed["v"] + 1
    for bad, code in [({"slide_id": 999}, "invalid_slide"), ({"slide_id": "1"}, "invalid_slide"),
                      ({"slide_id": True}, "invalid_slide"),
                      ({"results_visible": "yes"}, "invalid"), ({"voting_open": 1}, "invalid")]:
        res = admin.post(api(f"/presentations/{pid}/control"), json=bad)
        assert res.status_code == 422 and res.json() == {"detail": code}, bad
    other = add_slide(admin, create(admin, "Other")["id"], "likert")
    res = admin.post(api(f"/presentations/{pid}/control"), json={"slide_id": other["id"]})
    assert res.json() == {"detail": "invalid_slide"}
    assert admin.get(api("/presentations/999/live")).status_code == 404


def test_results_endpoint(admin: TestClient) -> None:
    made = create(admin)
    pid = made["id"]
    star = add_slide(admin, pid, "star_rating")
    cloud = add_slide(admin, pid, "word_cloud")
    control(admin, pid, slide_id=star["id"])
    respond(admin, made["code"], star["id"], 4)
    respond(admin, made["code"], star["id"], 5)
    out = admin.get(api(f"/presentations/{pid}/results")).json()
    assert [s["id"] for s in out["slides"]] == [star["id"], cloud["id"]]
    assert out["slides"][0]["results"] == {"n": 2, "counts": [0, 0, 0, 1, 1], "mean": 4.5}
    assert out["slides"][0]["responses"] == 2
    assert out["slides"][1]["results"] == {"n": 0, "words": [], "hidden": []}
    assert out["status"] == "open"
    admin.put(api(f"/presentations/{pid}"), json={"status": "closed"})
    assert admin.get(api(f"/presentations/{pid}/results")).json()["status"] == "closed"


def test_hide_open_text_response(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    pid = made["id"]
    text = add_slide(admin, pid, "open_text")
    control(admin, pid, slide_id=text["id"])
    respond(phone, made["code"], text["id"], "Keep it up")
    item = control(admin, pid)["slide"]["results"]["items"][0]
    assert item["hidden"] is False
    v = state(phone, made["code"])["v"]
    res = admin.post(api(f"/responses/{item['id']}/hide"), json={"hidden": True})
    assert res.json() == {"ok": True}
    assert admin.get(api(f"/presentations/{pid}/live")).json()["slide"]["results"]["items"][0][
        "hidden"] is True
    assert state(phone, made["code"])["v"] == v
    assert admin.post(api(f"/responses/{item['id']}/hide"), json={"hidden": "y"}).status_code == 422
    assert admin.post(api(f"/responses/{item['id']}/hide"), json={}).status_code == 422
    assert admin.post(api("/responses/999/hide"), json={"hidden": True}).json() == \
        {"detail": "not_found"}
    likert = add_slide(admin, pid, "likert")
    control(admin, pid, slide_id=likert["id"])
    respond(phone, made["code"], likert["id"], 3)
    rid = item["id"] + 1
    res = admin.post(api(f"/responses/{rid}/hide"), json={"hidden": True})
    assert res.status_code == 409 and res.json() == {"detail": "wrong_type"}


def test_hidden_words(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    pid = made["id"]
    cloud = add_slide(admin, pid, "word_cloud")
    control(admin, pid, slide_id=cloud["id"])
    respond(phone, made["code"], cloud["id"], ["Great", "rude!"], device=new_id())
    respond(phone, made["code"], cloud["id"], ["great"], device=new_id())
    url = api(f"/slides/{cloud['id']}/hidden-words")
    out = admin.post(url, json={"word": " RUDE ", "hidden": True}).json()
    assert out["settings"]["hidden_words"] == ["rude"] and out["responses"] == 2
    results = admin.get(api(f"/presentations/{pid}/live")).json()["slide"]["results"]
    assert results["words"] == [{"text": "great", "count": 2}]
    assert results["hidden"] == ["rude"]
    assert "hidden_words" not in state(phone, made["code"])["slide"]["settings"]
    back = admin.post(url, json={"word": "rude", "hidden": False}).json()
    assert back["settings"]["hidden_words"] == []
    for bad, code in [({"word": "", "hidden": True}, "invalid_word"),
                      ({"word": "!!!", "hidden": True}, "invalid_word"),
                      ({"word": "x" * 26, "hidden": True}, "invalid_word"),
                      ({"word": 5, "hidden": True}, "invalid_word"),
                      ({"word": "ok"}, "invalid")]:
        res = admin.post(url, json=bad)
        assert res.status_code == 422 and res.json() == {"detail": code}, bad
    likert = add_slide(admin, pid, "likert")
    res = admin.post(api(f"/slides/{likert['id']}/hidden-words"), json={"word": "x", "hidden": True})
    assert res.status_code == 409 and res.json() == {"detail": "wrong_type"}
    for index in range(200):
        admin.post(url, json={"word": f"w{index}", "hidden": True})
    res = admin.post(url, json={"word": "one-too-many", "hidden": True})
    assert res.json() == {"detail": "invalid_word"}
