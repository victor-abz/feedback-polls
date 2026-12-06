"""The in-memory presence counter, driven by a fake clock."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import presence as presence_module
from app.presence import Presence
from tests.conftest import FakeClock, create, new_id, state


def test_devices_expire_after_ttl() -> None:
    clock = FakeClock()
    counter = Presence(ttl=20, clock=clock)
    counter.touch(1, "a")
    counter.touch(1, "b")
    counter.touch(2, "a")
    assert (counter.count(1), counter.count(2), counter.count(3)) == (2, 1, 0)
    clock.advance(19.9)
    counter.touch(1, "a")
    assert counter.count(1) == 2
    clock.advance(0.1)
    assert counter.count(1) == 1 and counter.count(2) == 0
    clock.advance(20)
    assert counter.count(1) == 0


def test_touching_again_does_not_double_count() -> None:
    counter = Presence(ttl=20, clock=FakeClock())
    for _ in range(5):
        counter.touch(7, "same")
    assert counter.count(7) == 1


def test_forget() -> None:
    counter = Presence(ttl=20, clock=FakeClock())
    counter.touch(1, "a")
    counter.forget(1)
    counter.forget(99)
    assert counter.count(1) == 0


def test_device_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(presence_module, "MAX_DEVICES", 3)
    clock = FakeClock()
    counter = Presence(ttl=20, clock=clock)
    for device in "abcd":
        counter.touch(1, device)
    assert counter.count(1) == 3
    clock.advance(10)
    counter.touch(1, "a")
    clock.advance(10)
    counter.touch(1, "e")
    assert counter.count(1) == 2


def test_live_view_reports_presence(admin: TestClient, phone: TestClient,
                                    clock: FakeClock) -> None:
    one, two = create(admin), create(admin, "Second")
    for _ in range(3):
        state(phone, one["code"], new_id())
    state(phone, two["code"], new_id())
    live = lambda pid: admin.get(f"/admin/api/presentations/{pid}/live").json()  # noqa: E731
    assert live(one["id"])["present"] == 3 and live(two["id"])["present"] == 1
    clock.advance(20)
    assert live(one["id"])["present"] == 0
    assert admin.post(f"/admin/api/presentations/{one['id']}/control",
                      json={}).json()["present"] == 0


def test_state_without_device_is_not_counted(admin: TestClient, phone: TestClient,
                                             clock: FakeClock) -> None:
    made = create(admin)
    state(phone, made["code"])
    phone.get(f"/api/p/{made['code']}/state", params={"d": ""})
    phone.get("/api/p/999999/state", params={"d": new_id()})
    assert admin.get(f"/admin/api/presentations/{made['id']}/live").json()["present"] == 0
