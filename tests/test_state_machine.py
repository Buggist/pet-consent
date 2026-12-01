from __future__ import annotations

import threading
import time

import pytest

from app.state_machine import BusyError, DndError, State, StateMachine

CFG = {
    "timeout_seconds": 5,
    "grace_seconds": 2,
    "lease_seconds": 0,
    "max_lease_seconds": 0,
    "waiting_max_seconds": 30,
    "paused_max_seconds": 20,
    "auto_grant_waiting": True,
    "auto_resume_paused": True,
    "auto_grant_idle_seconds": 60,
    "waiting_retry_seconds": 10,
    "timeout_always_grant": True,
    "idle_gate_seconds": 60,
}


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def wall(self) -> float:
        return 1_700_000_000.0 + (self.t - 1000.0)

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture()
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture()
def machine(clock: FakeClock) -> StateMachine:
    return StateMachine(dict(CFG), clock=clock, wall=clock.wall)


def test_request_accept_grant(machine: StateMachine) -> None:
    req = machine.request("dsh", "整理下载文件夹", ["mouse", "keyboard"], eta_seconds=120)
    assert req.state is State.PENDING
    assert machine.active() is req
    events = machine.drain_events()
    assert events[0]["type"] == "request_created"
    assert events[0]["request"]["scope_labels"] == ["鼠标", "键盘"]

    assert machine.accept(req.id) is True
    data = machine.request_dict(req.id)
    assert data["state"] == "granted"
    assert data["timeout_granted"] is False
    assert data["granted_scopes"] == ["mouse", "keyboard"]
    assert data["remaining_seconds"] is None
    assert machine.snapshot()["unlimited_lease"] is True
    assert machine.drain_events()[-1]["type"] == "granted"


def test_defer_then_accept(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test", ["mouse"])
    assert machine.defer(req.id) is True
    assert machine.request_dict(req.id)["state"] == "waiting"
    clock.advance(5)
    assert machine.accept(req.id) is True
    assert machine.request_dict(req.id)["state"] == "granted"


def test_deny(machine: StateMachine) -> None:
    req = machine.request("dsh", "test")
    assert machine.deny(req.id) is True
    data = machine.request_dict(req.id)
    assert data["state"] == "denied"
    assert machine.active() is None


def test_timeout_grants(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    clock.advance(6)
    machine.tick(user_idle_seconds=0)
    data = machine.request_dict(req.id)
    assert data["state"] == "granted"
    assert data["timeout_granted"] is True
    assert data["decision"] == "timeout"
    assert any(e["type"] == "timeout_granted" for e in machine.drain_events())


def test_timeout_strict_denies_when_active(clock: FakeClock) -> None:
    cfg = dict(CFG, timeout_always_grant=False)
    machine = StateMachine(cfg, clock=clock, wall=clock.wall)
    req = machine.request("dsh", "test")
    clock.advance(6)
    machine.tick(user_idle_seconds=5)
    assert machine.request_dict(req.id)["state"] == "denied"
    assert any(e["type"] == "timeout_denied" for e in machine.drain_events())


def test_timeout_idle_grants_when_strict(clock: FakeClock) -> None:
    cfg = dict(CFG, timeout_always_grant=False)
    machine = StateMachine(cfg, clock=clock, wall=clock.wall)
    req = machine.request("dsh", "test")
    clock.advance(6)
    machine.tick(user_idle_seconds=120)
    data = machine.request_dict(req.id)
    assert data["state"] == "granted"
    assert data["decision"] == "timeout_idle"


def test_busy(machine: StateMachine) -> None:
    machine.request("dsh", "first")
    with pytest.raises(BusyError):
        machine.request("other", "second")


def test_revoke_then_renew(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    clock.advance(1)
    assert machine.revoke(req.id, "hotkey") is True
    assert machine.request_dict(req.id)["state"] == "revoked"
    assert machine.renew(req.id)["state"] == "revoked"
    assert any(e["type"] == "revoked" for e in machine.drain_events())


def test_unlimited_grant_does_not_expire(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    clock.advance(24 * 3600)
    machine.tick(user_idle_seconds=0)
    data = machine.request_dict(req.id)
    assert data["state"] == "granted"
    assert data["remaining_seconds"] is None


def test_renew_is_optional_for_unlimited(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    clock.advance(500)
    data = machine.renew(req.id)
    assert data["state"] == "granted"
    assert data["remaining_seconds"] is None


def test_legacy_lease_still_supported(clock: FakeClock) -> None:
    cfg = dict(CFG, lease_seconds=10, max_lease_seconds=60)
    machine = StateMachine(cfg, clock=clock, wall=clock.wall)
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    clock.advance(13)
    machine.tick()
    data = machine.request_dict(req.id)
    assert data["state"] == "expired"
    assert data["decision"] == "lease_expired"


def test_countdown_pause_freezes_timeout(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    clock.advance(2)
    assert machine.pause_countdown(req.id) is True
    data = machine.request_dict(req.id)
    assert data["countdown_paused"] is True
    frozen = data["remaining_seconds"]

    clock.advance(100)
    machine.tick(user_idle_seconds=0)
    data = machine.request_dict(req.id)
    assert data["state"] == "pending"
    assert data["remaining_seconds"] == pytest.approx(frozen)

    assert machine.resume_countdown(req.id) is True
    data = machine.request_dict(req.id)
    assert data["countdown_paused"] is False
    assert data["remaining_seconds"] == pytest.approx(frozen)

    clock.advance(frozen + 0.5)
    machine.tick(user_idle_seconds=0)
    assert machine.request_dict(req.id)["state"] == "granted"


def test_pause_resume(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    clock.advance(3)
    assert machine.pause(req.id, "user_input") is True
    assert machine.request_dict(req.id)["state"] == "paused"
    clock.advance(5)
    assert machine.resume(req.id) is True
    data = machine.request_dict(req.id)
    assert data["state"] == "granted"
    assert data["remaining_seconds"] is None


def test_release(machine: StateMachine) -> None:
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    assert machine.release(req.id) is True
    assert machine.request_dict(req.id)["state"] == "released"


def test_release_before_grant_withdraws_the_pending_request(machine: StateMachine) -> None:
    req = machine.request("dsh", "test")
    assert machine.release(req.id) is True
    assert machine.request_dict(req.id)["state"] == "denied"
    assert machine.active() is None


def test_waiting_timeout_grants_when_idle(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    machine.defer(req.id)
    clock.advance(31)
    machine.tick(user_idle_seconds=120)
    data = machine.request_dict(req.id)
    assert data["state"] == "granted"
    assert data["decision"] == "waiting_timeout"
    assert any(
        e["type"] == "timeout_granted" and e.get("by") == "waiting_timeout"
        for e in machine.drain_events()
    )


def test_waiting_timeout_waits_while_active(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    machine.defer(req.id)
    clock.advance(31)
    machine.tick(user_idle_seconds=5)
    assert machine.request_dict(req.id)["state"] == "waiting"

    clock.advance(10)
    machine.tick(user_idle_seconds=120)
    assert machine.request_dict(req.id)["state"] == "granted"


def test_waiting_expiry_when_auto_grant_disabled(clock: FakeClock) -> None:
    cfg = dict(CFG, auto_grant_waiting=False)
    machine = StateMachine(cfg, clock=clock, wall=clock.wall)
    req = machine.request("dsh", "test")
    machine.defer(req.id)
    clock.advance(31)
    machine.tick(user_idle_seconds=120)
    assert machine.request_dict(req.id)["state"] == "expired"


def test_pause_timeout_resumes_when_idle(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    machine.pause(req.id, "user_input")
    clock.advance(21)
    machine.tick(user_idle_seconds=120)
    data = machine.request_dict(req.id)
    assert data["state"] == "granted"
    assert data["decision"] == "pause_timeout"
    assert any(e["type"] == "resumed" and e.get("by") == "timeout" for e in machine.drain_events())


def test_pause_timeout_waits_while_active(machine: StateMachine, clock: FakeClock) -> None:
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    machine.pause(req.id, "user_input")
    clock.advance(21)
    machine.tick(user_idle_seconds=5)
    assert machine.request_dict(req.id)["state"] == "paused"
    machine.tick(user_idle_seconds=120)
    assert machine.request_dict(req.id)["state"] == "granted"


def test_pause_expiry_when_auto_resume_disabled(clock: FakeClock) -> None:
    cfg = dict(CFG, auto_resume_paused=False)
    machine = StateMachine(cfg, clock=clock, wall=clock.wall)
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    machine.pause(req.id, "user_input")
    clock.advance(21)
    machine.tick(user_idle_seconds=120)
    assert machine.request_dict(req.id)["state"] == "expired"


def test_done_notice_releases_active(machine: StateMachine) -> None:
    req = machine.request("dsh", "test")
    machine.accept(req.id)
    machine.drain_events()
    result = machine.notice("本轮完成", kind="done")
    data = machine.request_dict(req.id)
    assert data["state"] == "released"
    assert machine.active() is None
    assert result["released"] is True
    events = machine.drain_events()
    assert [e["type"] for e in events] == ["notice"]
    assert events[0]["text"] == "本轮完成"
    assert events[0]["kind"] == "done"


def test_done_notice_cancels_pending(machine: StateMachine) -> None:
    req = machine.request("dsh", "test")
    machine.drain_events()
    result = machine.notice("本轮结束", kind="done")
    assert machine.request_dict(req.id)["state"] == "denied"
    assert machine.active() is None
    assert result["released"] is True
    event = machine.drain_events()[-1]
    assert event["type"] == "notice"
    assert event["kind"] == "done"


def test_done_notice_does_not_steal_another_agents_claim(machine: StateMachine) -> None:
    req = machine.request("agent-1", "整理文件")
    machine.accept(req.id)
    machine.drain_events()

    result = machine.notice("本轮完成", kind="done", requester="agent-2")
    assert machine.request_dict(req.id)["state"] == "granted"
    assert machine.active() is not None
    assert result["released"] is False
    event = machine.drain_events()[-1]
    assert event["type"] == "notice"
    assert event["released"] is False

    machine.notice("本轮完成", kind="done", requester="agent-1")
    assert machine.active() is None
    assert machine.drain_events()[-1]["released"] is True


def test_done_notice_with_request_id_targets_exactly_that_request(
    machine: StateMachine,
) -> None:
    req = machine.request("agent-1", "整理文件")
    machine.accept(req.id)
    machine.notice("done", kind="done", request_id="req_someone_else")
    assert machine.active() is not None
    machine.notice("done", kind="done", request_id=req.id)
    assert machine.active() is None



def test_dnd(machine: StateMachine, clock: FakeClock) -> None:
    machine.set_dnd(1)
    with pytest.raises(DndError):
        machine.request("dsh", "test")
    clock.advance(61)
    machine.request("dsh", "after dnd")


def test_notice_event_carries_kind_and_sound(machine: StateMachine) -> None:
    result = machine.notice("需要你看一下窗口", kind="question")
    assert result["kind"] == "question"
    event = machine.drain_events()[-1]
    assert event["type"] == "notice"
    assert event["text"] == "需要你看一下窗口"
    assert event["sound"] is True
    assert event["released"] is False


def test_notice_with_unknown_kind_falls_back_to_action(machine: StateMachine) -> None:
    result = machine.notice("随便", kind="nonsense")
    assert result["kind"] == "action"


def test_question_and_action_notices_keep_the_claim(machine: StateMachine) -> None:
    req = machine.request("dsh", "看图")
    machine.accept(req.id)
    assert machine.notice("要我回答什么？", kind="question")["released"] is False
    assert machine.notice("请把窗口拖到左边", kind="action")["released"] is False
    assert machine.active() is not None


def test_info_notice_is_silent_by_default(machine: StateMachine) -> None:
    machine.notify("正在整理 3/12", 3)
    event = machine.drain_events()[-1]
    assert event["type"] == "notice"
    assert event["kind"] == "info"
    assert event["sound"] is False
    assert event["text"] == "正在整理 3/12"


def test_long_poll_wakes_as_soon_as_the_grant_is_revoked(
    machine: StateMachine,
) -> None:
    """A revoke must reach a blocked watcher at once, not on the next poll."""
    req = machine.request("dsh", "整理下载文件夹", ["mouse"])
    machine.accept(req.id)
    threading.Timer(0.1, lambda: machine.revoke(req.id, "hotkey")).start()

    started = time.monotonic()
    data, timed_out = machine.wait_until_not_granted(req.id, 5.0)
    elapsed = time.monotonic() - started

    assert data["state"] == "revoked"
    assert timed_out is False
    assert elapsed < 2.0  # woke on the notification, not on the 5s deadline


def test_long_poll_times_out_while_still_granted() -> None:
    machine = StateMachine(dict(CFG))  # real clock: the wait must be real too
    req = machine.request("dsh", "整理下载文件夹", ["mouse"])
    machine.accept(req.id)

    started = time.monotonic()
    data, timed_out = machine.wait_until_not_granted(req.id, 0.25)
    elapsed = time.monotonic() - started

    assert data["state"] == "granted"
    assert timed_out is True
    assert 0.2 <= elapsed < 2.0

