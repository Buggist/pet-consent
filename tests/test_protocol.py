from __future__ import annotations

import threading
import time

import pytest
import requests

import app.protocol as protocol
from app.protocol import ApiServer
from app.state_machine import StateMachine

TOKEN = "test-token-123"
CFG = {
    "port": 39771,
    "timeout_seconds": 20,
    "grace_seconds": 0,
    "lease_seconds": 0,
    "max_lease_seconds": 0,
    "waiting_max_seconds": 30,
    "paused_max_seconds": 60,
    "timeout_always_grant": True,
}


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(protocol, "RUNTIME_PATH", tmp_path / "runtime.json")
    machine = StateMachine(dict(CFG))
    api = ApiServer(machine, dict(CFG), TOKEN)
    port = api.start()
    time.sleep(0.1)
    base = f"http://127.0.0.1:{port}"
    yield base, machine, api
    api.stop()


def headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


def test_health_and_state(server) -> None:
    base, _machine, _api = server
    r = requests.get(base + "/v1/health", headers=headers(), timeout=3)
    assert r.status_code == 200
    assert r.json()["ok"] is True

    r = requests.get(base + "/v1/state", headers=headers(), timeout=3)
    assert r.status_code == 200
    assert r.json()["state"] == "idle"


def test_unauthorized(server) -> None:
    base, _machine, _api = server
    r = requests.get(base + "/v1/state", timeout=3)
    assert r.status_code == 401


def test_request_lifecycle(server) -> None:
    base, machine, _api = server
    r = requests.post(
        base + "/v1/requests",
        headers=headers(),
        json={"requester": "dsh", "reason": "整理下载", "scopes": ["mouse"]},
        timeout=3,
    )
    assert r.status_code == 201
    req = r.json()
    assert req["state"] == "pending"
    rid = req["id"]

    machine.accept(rid)
    r = requests.get(base + f"/v1/requests/{rid}", headers=headers(), timeout=3)
    assert r.json()["state"] == "granted"

    r = requests.post(base + f"/v1/requests/{rid}/renew", headers=headers(), json={}, timeout=3)
    assert r.status_code == 200
    assert r.json()["state"] == "granted"

    r = requests.post(base + f"/v1/requests/{rid}/release", headers=headers(), json={}, timeout=3)
    assert r.status_code == 200
    assert r.json()["state"] == "released"


def test_turn_complete_releases_active(server) -> None:
    base, machine, _api = server
    r = requests.post(
        base + "/v1/requests",
        headers=headers(),
        json={"requester": "dsh", "reason": "turn end"},
        timeout=3,
    )
    rid = r.json()["id"]
    machine.accept(rid)

    r = requests.post(
        base + "/v1/turn-complete",
        headers=headers(),
        json={"text": "本轮完成"},
        timeout=3,
    )
    assert r.status_code == 200
    assert r.json()["state"] == "idle"
    assert machine.request_dict(rid)["state"] == "released"


def test_notice_question_is_the_single_entry_point(server) -> None:
    base, machine, _api = server
    machine.drain_events()
    r = requests.post(
        base + "/v1/notice",
        headers=headers(),
        json={"text": "要选哪个？", "kind": "question", "requester": "dsh"},
        timeout=3,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["kind"] == "question"
    assert body["released"] is False

    event = machine.drain_events()[-1]
    assert event["type"] == "notice"
    assert event["kind"] == "question"
    assert event["text"] == "要选哪个？"
    assert event["sound"] is True


def test_notice_done_releases_and_reports_it(server) -> None:
    base, machine, _api = server
    r = requests.post(
        base + "/v1/requests",
        headers=headers(),
        json={"requester": "dsh", "reason": "turn end"},
        timeout=3,
    )
    rid = r.json()["id"]
    machine.accept(rid)

    r = requests.post(
        base + "/v1/notice",
        headers=headers(),
        json={"text": "好了", "kind": "done", "requester": "dsh"},
        timeout=3,
    )
    assert r.status_code == 200
    assert r.json()["released"] is True
    assert machine.request_dict(rid)["state"] == "released"


def test_notice_can_opt_out_of_the_chime(server) -> None:
    base, machine, _api = server
    machine.drain_events()
    requests.post(
        base + "/v1/notice",
        headers=headers(),
        json={"text": "进度 3/12", "kind": "info", "sound": False},
        timeout=3,
    )
    event = machine.drain_events()[-1]
    assert event["kind"] == "info"
    assert event["sound"] is False


def test_deprecated_message_route_goes_through_notice(server) -> None:
    base, machine, _api = server
    machine.drain_events()
    r = requests.post(
        base + "/v1/messages",
        headers=headers(),
        json={"text": "正在整理", "duration": 3},
        timeout=3,
    )
    assert r.status_code == 200
    event = machine.drain_events()[-1]
    assert event["type"] == "notice"
    assert event["kind"] == "info"
    assert event["sound"] is False


def test_busy(server) -> None:
    base, _machine, _api = server
    first = requests.post(
        base + "/v1/requests", headers=headers(),
        json={"requester": "dsh", "reason": "one"}, timeout=3,
    )
    assert first.status_code == 201
    second = requests.post(
        base + "/v1/requests", headers=headers(),
        json={"requester": "dsh", "reason": "two"}, timeout=3,
    )
    assert second.status_code == 409


def test_busy_names_the_holder(server) -> None:
    base, _machine, _api = server
    first = requests.post(
        base + "/v1/requests", headers=headers(),
        json={"requester": "agent-1", "reason": "整理下载"}, timeout=3,
    )
    assert first.status_code == 201
    second = requests.post(
        base + "/v1/requests", headers=headers(),
        json={"requester": "agent-2", "reason": "截图"}, timeout=3,
    )
    assert second.status_code == 409
    body = second.json()
    assert body["error"] == "busy"
    assert body["active_requester"] == "agent-1"
    assert body["active_state"] == "pending"
    assert body["active_elapsed_seconds"] is not None
    assert "agent-1" in body["message"]
    assert "占用" in body["message"]


def test_turn_complete_from_another_agent_keeps_the_claim(server) -> None:
    base, machine, _api = server
    first = requests.post(
        base + "/v1/requests", headers=headers(),
        json={"requester": "agent-1", "reason": "整理下载"}, timeout=3,
    )
    rid = first.json()["id"]
    machine.accept(rid)

    other = requests.post(
        base + "/v1/turn-complete", headers=headers(),
        json={"text": "done", "requester": "agent-2"}, timeout=3,
    )
    assert other.status_code == 200
    assert other.json()["state"] == "granted"
    assert machine.request_dict(rid)["state"] == "granted"

    own = requests.post(
        base + "/v1/turn-complete", headers=headers(),
        json={"text": "done", "requester": "agent-1"}, timeout=3,
    )
    assert own.status_code == 200
    assert own.json()["state"] == "idle"


def test_dnd(server) -> None:
    base, _machine, _api = server
    r = requests.post(base + "/v1/dnd", headers=headers(), json={"minutes": 1}, timeout=3)
    assert r.status_code == 200
    r = requests.post(
        base + "/v1/requests", headers=headers(),
        json={"requester": "dsh", "reason": "dnd"}, timeout=3,
    )
    assert r.status_code == 423


def test_wait_endpoint_returns_the_moment_of_the_revoke(server) -> None:
    base, machine, _api = server
    r = requests.post(
        base + "/v1/requests", headers=headers(),
        json={"requester": "dsh", "reason": "看图"}, timeout=3,
    )
    rid = r.json()["id"]
    machine.accept(rid)
    threading.Timer(0.15, lambda: machine.revoke(rid, "hotkey")).start()

    started = time.monotonic()
    r = requests.get(
        base + f"/v1/requests/{rid}/wait?timeout=10", headers=headers(), timeout=15
    )
    elapsed = time.monotonic() - started

    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "revoked"
    assert body["long_poll_timed_out"] is False
    assert elapsed < 3


def test_wait_endpoint_times_out_without_a_state_change(server) -> None:
    base, machine, _api = server
    r = requests.post(
        base + "/v1/requests", headers=headers(),
        json={"requester": "dsh", "reason": "看图"}, timeout=3,
    )
    rid = r.json()["id"]
    machine.accept(rid)

    r = requests.get(
        base + f"/v1/requests/{rid}/wait?timeout=0", headers=headers(), timeout=5
    )
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "granted"
    assert body["long_poll_timed_out"] is True
