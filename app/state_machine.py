"""Consent state machine.

The machine is deliberately Qt-free and thread-safe: the HTTP server mutates it
from worker threads, the UI drains its event queue on the GUI thread.

States
------
pending   request shown, waiting for the human (countdown running)
waiting   human said "wait for me"; the agent is suspended until they yield
granted   the agent owns mouse/keyboard/screen for a lease
paused    a real human input was detected during a grant; agent must yield
denied    human said "not now" (or a soft timeout rejection)
revoked   human took the computer back
expired   lease / waiting / pause timed out, or the request was released
released  agent finished and returned control
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from .config import DEFAULTS, Config

SCOPE_LABELS: dict[str, str] = {
    "screen": "只读屏幕",
    "mouse": "鼠标",
    "keyboard": "键盘",
    "foreground": "切换前台",
}


class State(str, Enum):
    PENDING = "pending"
    WAITING = "waiting"
    GRANTED = "granted"
    PAUSED = "paused"
    DENIED = "denied"
    REVOKED = "revoked"
    EXPIRED = "expired"
    RELEASED = "released"


TERMINAL = {State.DENIED, State.REVOKED, State.EXPIRED, State.RELEASED}


class BusyError(RuntimeError):
    def __init__(self, active_id: str):
        super().__init__(f"another request is active: {active_id}")
        self.active_id = active_id


class DndError(RuntimeError):
    pass


class NotFoundError(KeyError):
    pass


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


@dataclass
class Request:
    id: str
    requester: str
    reason: str
    scopes: list[str]
    eta_seconds: int
    urgency: str
    timeout_seconds: int
    created_at: float
    created_mono: float
    deadline_mono: float
    countdown_paused_mono: float | None = None
    state: State = State.PENDING
    decision: str | None = None
    decided_at: float | None = None
    granted_mono: float | None = None
    start_after_mono: float | None = None
    start_after: float | None = None
    lease_deadline_mono: float | None = None
    lease_expires_at: float | None = None
    last_renew_mono: float | None = None
    granted_scopes: list[str] = field(default_factory=list)
    timeout_granted: bool = False
    waiting_deadline_mono: float | None = None
    paused_at: float | None = None
    pause_reason: str | None = None
    paused_remaining: float | None = None

    def remaining_seconds(self, now_mono: float) -> float | None:
        if self.state is State.PENDING:
            return max(0.0, self.deadline_mono - now_mono)
        if self.state is State.WAITING and self.waiting_deadline_mono:
            return max(0.0, self.waiting_deadline_mono - now_mono)
        if self.state is State.GRANTED and self.lease_deadline_mono:
            return max(0.0, self.lease_deadline_mono - now_mono)
        if self.state is State.PAUSED and self.paused_remaining is not None:
            return max(0.0, self.paused_remaining)
        # None means "no expiry" (the default, unlimited grant).
        return None

    def to_dict(self, now_mono: float, now_wall: float) -> dict[str, Any]:
        effective_now = now_mono
        if self.state is State.PENDING and self.countdown_paused_mono is not None:
            effective_now = self.countdown_paused_mono
        remaining = self.remaining_seconds(effective_now)
        return {
            "id": self.id,
            "requester": self.requester,
            "reason": self.reason,
            "scopes": list(self.scopes),
            "scope_labels": [SCOPE_LABELS.get(s, s) for s in self.scopes],
            "eta_seconds": self.eta_seconds,
            "urgency": self.urgency,
            "timeout_seconds": self.timeout_seconds,
            "state": self.state.value,
            "decision": self.decision,
            "created_at": _iso(self.created_at),
            "decided_at": _iso(self.decided_at),
            "granted_at": _iso(
                self.start_after if self.granted_mono is not None else None
            ),
            "start_after": _iso(self.start_after),
            "lease_expires_at": _iso(self.lease_expires_at),
            "granted_scopes": list(self.granted_scopes),
            "timeout_granted": self.timeout_granted,
            "countdown_paused": self.countdown_paused_mono is not None,
            "remaining_seconds": None if remaining is None else round(remaining, 1),
            "elapsed_seconds": round(max(0.0, now_mono - self.created_mono), 1),
            "paused_reason": self.pause_reason,
            "server_now": _iso(now_wall),
        }


class StateMachine:
    def __init__(
        self,
        config: Config | dict[str, Any] | None = None,
        clock=time.monotonic,
        wall=time.time,
    ):
        if isinstance(config, Config):
            self.cfg = dict(config.data)
        elif isinstance(config, dict):
            self.cfg = {**DEFAULTS, **config}
        else:
            self.cfg = dict(DEFAULTS)
        self._clock = clock
        self._wall = wall
        self._lock = threading.RLock()
        # Guards long polls (/v1/requests/{id}/wait) so a revoke reaches the
        # agent immediately instead of at the next CLI poll interval.
        self._cond = threading.Condition(self._lock)
        self._requests: dict[str, Request] = {}
        self._active_id: str | None = None
        self._events: list[dict[str, Any]] = []
        self._seq = 0
        self._dnd_until_mono = 0.0
        self._dnd_until_wall = 0.0

    # ------------------------------------------------------------------ utils
    def _now(self) -> tuple[float, float]:
        return self._clock(), self._wall()

    def _emit(self, type_: str, req: Request | None, **extra: Any) -> dict[str, Any]:
        mono, wall = self._now()
        event: dict[str, Any] = {
            "seq": self._seq + 1,
            "type": type_,
            "at": _iso(wall),
        }
        self._seq += 1
        if req is not None:
            event["request"] = req.to_dict(mono, wall)
        event.update(extra)
        self._events.append(event)
        # Every state change ends here, so this is the one place that has to
        # wake blocked long polls. Called with the lock held (RLock).
        self._cond.notify_all()
        return event

    def drain_events(self) -> list[dict[str, Any]]:
        with self._lock:
            events = self._events
            self._events = []
            return events

    def _get_locked(self, rid: str) -> Request:
        req = self._requests.get(rid)
        if req is None:
            raise NotFoundError(rid)
        return req

    def _active_locked(self) -> Request | None:
        if not self._active_id:
            return None
        req = self._requests.get(self._active_id)
        if req is None or req.state in TERMINAL:
            return None
        return req

    # --------------------------------------------------------------- querying
    def get(self, rid: str) -> Request | None:
        with self._lock:
            return self._requests.get(rid)

    def request_dict(self, rid: str) -> dict[str, Any]:
        with self._lock:
            req = self._get_locked(rid)
            mono, wall = self._now()
            return req.to_dict(mono, wall)

    def active(self) -> Request | None:
        with self._lock:
            return self._active_locked()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            mono, wall = self._now()
            active = self._active_locked()
            return {
                "state": "idle" if active is None else active.state.value,
                "active": active.to_dict(mono, wall) if active else None,
                "dnd": self._is_dnd_locked(),
                "dnd_remaining_seconds": max(0, round(self._dnd_until_mono - mono, 1)),
                "server_now": _iso(wall),
                "timeout_seconds": self.cfg["timeout_seconds"],
                "lease_seconds": self.cfg["lease_seconds"],
                "max_lease_seconds": self.cfg["max_lease_seconds"],
                "unlimited_lease": float(self.cfg["lease_seconds"]) <= 0,
            }

    def wait_until_not_granted(
        self, rid: str, timeout: float = 45.0
    ) -> tuple[dict[str, Any], bool]:
        """Block until the request stops being granted, or ``timeout`` elapses.

        Returns ``(request_dict, timed_out)``. A revoke from the UI happens on
        the Qt thread and wakes this up immediately, so ``petctl watch`` reports
        the takeover within milliseconds instead of on its next poll.
        """
        deadline = self._clock() + max(0.0, float(timeout))
        with self._cond:
            while True:
                req = self._get_locked(rid)
                mono, wall = self._now()
                if req.state is not State.GRANTED:
                    return req.to_dict(mono, wall), False
                remaining = deadline - self._clock()
                if remaining <= 0:
                    return req.to_dict(mono, wall), True
                # Cap the sleep so a fake/test clock and a missed notification
                # cannot park the caller forever.
                self._cond.wait(min(remaining, 1.0))

    # ------------------------------------------------------------------- dnd
    def _is_dnd_locked(self) -> bool:
        return self._clock() < self._dnd_until_mono

    def is_dnd(self) -> bool:
        with self._lock:
            return self._is_dnd_locked()

    def set_dnd(self, minutes: float) -> None:
        with self._lock:
            mono, wall = self._now()
            minutes = max(0.0, min(24 * 60.0, float(minutes)))
            self._dnd_until_mono = mono + minutes * 60.0
            self._dnd_until_wall = wall + minutes * 60.0
            self._emit("dnd_changed", None, dnd_minutes=minutes)

    # --------------------------------------------------------------- requests
    def request(
        self,
        requester: str,
        reason: str,
        scopes: list[str] | None = None,
        eta_seconds: int = 120,
        urgency: str = "normal",
        timeout_seconds: int | None = None,
    ) -> Request:
        with self._lock:
            if self._is_dnd_locked():
                raise DndError("do-not-disturb is active")
            active = self._active_locked()
            if active is not None:
                raise BusyError(active.id)
            selected = [s for s in (scopes or ["mouse", "keyboard"]) if s in SCOPE_LABELS]
            if not selected:
                selected = ["mouse", "keyboard"]
            timeout = int(timeout_seconds or self.cfg["timeout_seconds"])
            timeout = max(5, min(300, timeout))
            mono, wall = self._now()
            req = Request(
                id="req_" + uuid.uuid4().hex[:10],
                requester=(requester or "unknown")[:64],
                reason=(reason or "").strip()[:500] or "未说明",
                scopes=selected,
                eta_seconds=max(1, min(24 * 3600, int(eta_seconds))),
                urgency=(urgency or "normal")[:16],
                timeout_seconds=timeout,
                created_at=wall,
                created_mono=mono,
                deadline_mono=mono + timeout,
            )
            self._requests[req.id] = req
            self._active_id = req.id
            self._emit("request_created", req)
            return req

    def accept(self, rid: str, by: str = "user") -> bool:
        with self._lock:
            req = self._get_locked(rid)
            if req.state not in (State.PENDING, State.WAITING):
                return False
            self._grant_locked(req, decision="accepted", by=by)
            return True

    def defer(self, rid: str) -> bool:
        with self._lock:
            req = self._get_locked(rid)
            if req.state is not State.PENDING:
                return False
            mono, wall = self._now()
            req.state = State.WAITING
            req.decision = "deferred"
            req.decided_at = wall
            req.countdown_paused_mono = None
            req.waiting_deadline_mono = mono + self.cfg["waiting_max_seconds"]
            self._emit("deferred", req)
            return True

    def pause_countdown(self, rid: str) -> bool:
        with self._lock:
            req = self._get_locked(rid)
            if req.state is not State.PENDING or req.countdown_paused_mono is not None:
                return False
            req.countdown_paused_mono = self._clock()
            self._emit("countdown_paused", req)
            return True

    def resume_countdown(self, rid: str) -> bool:
        with self._lock:
            req = self._get_locked(rid)
            if req.countdown_paused_mono is None:
                return False
            mono, _wall = self._now()
            req.deadline_mono += max(0.0, mono - req.countdown_paused_mono)
            req.countdown_paused_mono = None
            self._emit("countdown_resumed", req)
            return True

    def deny(self, rid: str, reason: str = "user") -> bool:
        with self._lock:
            req = self._get_locked(rid)
            if req.state not in (State.PENDING, State.WAITING):
                return False
            self._finish_locked(req, State.DENIED, f"denied:{reason}", "denied")
            return True

    def cancel(self, rid: str, reason: str = "requester") -> bool:
        with self._lock:
            req = self._get_locked(rid)
            if req.state in (State.PENDING, State.WAITING):
                self._finish_locked(req, State.DENIED, f"cancelled:{reason}", "cancelled")
                return True
            if req.state in (State.GRANTED, State.PAUSED):
                self._finish_locked(req, State.REVOKED, f"cancelled:{reason}", "revoked")
                return True
            return False

    def revoke(self, rid: str, reason: str = "user") -> bool:
        with self._lock:
            req = self._get_locked(rid)
            if req.state in (State.PENDING, State.WAITING):
                self._finish_locked(req, State.DENIED, f"revoked:{reason}", "revoked")
                return True
            if req.state in (State.GRANTED, State.PAUSED):
                self._finish_locked(req, State.REVOKED, f"revoked:{reason}", "revoked")
                return True
            return False

    def release(self, rid: str) -> bool:
        """Give the claim back, whatever stage it reached.

        A pending/waiting request has no grant yet, so "release" means
        "withdraw it" — otherwise the countdown keeps running and the agent
        that already gave up ends up holding the desktop 20s later.
        """
        with self._lock:
            req = self._get_locked(rid)
            if req.state in (State.PENDING, State.WAITING):
                self._finish_locked(req, State.DENIED, "released", "cancelled")
                return True
            if req.state in (State.GRANTED, State.PAUSED):
                self._finish_locked(req, State.RELEASED, "released", "released")
                return True
            return False

    def renew(self, rid: str) -> dict[str, Any]:
        with self._lock:
            req = self._get_locked(rid)
            mono, wall = self._now()
            if req.state is not State.GRANTED:
                return req.to_dict(mono, wall)
            # Unlimited grant: renew is a harmless no-op kept for older callers.
            if req.lease_deadline_mono is None:
                req.last_renew_mono = mono
                return req.to_dict(mono, wall)
            if mono >= req.lease_deadline_mono:
                self._finish_locked(req, State.EXPIRED, "lease_expired", "lease_expired")
                return req.to_dict(mono, wall)
            assert req.granted_mono is not None
            hard_deadline = None
            if self.cfg["max_lease_seconds"] > 0:
                hard_deadline = req.granted_mono + self.cfg["max_lease_seconds"]
            new_deadline = mono + self.cfg["lease_seconds"]
            if hard_deadline is not None:
                new_deadline = min(new_deadline, hard_deadline)
            if req.lease_deadline_mono is None or new_deadline > req.lease_deadline_mono:
                req.lease_deadline_mono = new_deadline
                req.lease_expires_at = wall + (new_deadline - mono)
                req.last_renew_mono = mono
            return req.to_dict(mono, wall)

    def pause(self, rid: str, reason: str = "user_input") -> bool:
        with self._lock:
            req = self._get_locked(rid)
            if req.state is not State.GRANTED:
                return False
            mono, wall = self._now()
            if req.lease_deadline_mono is None:
                req.paused_remaining = None
            else:
                req.paused_remaining = max(0.0, req.lease_deadline_mono - mono)
            req.state = State.PAUSED
            req.paused_at = wall
            req.pause_reason = reason
            self._emit("paused", req)
            return True

    def resume(self, rid: str) -> bool:
        with self._lock:
            req = self._get_locked(rid)
            if req.state is not State.PAUSED:
                return False
            self._resume_locked(req, by="user")
            return True

    def _resume_locked(self, req: Request, by: str = "user") -> None:
        mono, wall = self._now()
        remaining = req.paused_remaining
        req.state = State.GRANTED
        req.paused_at = None
        req.pause_reason = None
        req.paused_remaining = None
        if remaining is None:
            req.lease_deadline_mono = None
            req.lease_expires_at = None
        else:
            remaining = max(remaining, 10.0)
            req.lease_deadline_mono = mono + remaining
            req.lease_expires_at = wall + remaining
        req.decision = "pause_timeout" if by == "timeout" else "resumed"
        if by == "timeout":
            req.timeout_granted = True
        self._emit("resumed", req, by=by)

    # ------------------------------------------------------------------ tick
    def tick(self, user_idle_seconds: float | None = None) -> None:
        with self._lock:
            req = self._active_locked()
            if req is None:
                return
            mono, wall = self._now()

            if (
                req.state is State.PENDING
                and req.countdown_paused_mono is None
                and mono >= req.deadline_mono
            ):
                if self.cfg.get("timeout_always_grant", True):
                    self._grant_locked(req, decision="timeout", by="timeout")
                elif (
                    user_idle_seconds is not None
                    and user_idle_seconds >= self.cfg["idle_gate_seconds"]
                ):
                    self._grant_locked(req, decision="timeout_idle", by="timeout")
                else:
                    self._finish_locked(
                        req, State.DENIED, "timeout_active", "timeout_denied"
                    )
                return

            if (
                req.state is State.WAITING
                and req.waiting_deadline_mono is not None
                and mono >= req.waiting_deadline_mono
            ):
                if self.cfg.get("auto_grant_waiting", True):
                    # Silence is consent, but do not grab the computer while
                    # the human is actively using it. Once they have been idle
                    # for the threshold, the pending "wait" becomes a grant.
                    if (
                        user_idle_seconds is not None
                        and user_idle_seconds >= self.cfg["auto_grant_idle_seconds"]
                    ):
                        self._grant_locked(req, decision="waiting_timeout", by="waiting_timeout")
                    else:
                        req.waiting_deadline_mono = (
                            mono + max(10.0, float(self.cfg["waiting_retry_seconds"]))
                        )
                else:
                    self._finish_locked(
                        req, State.EXPIRED, "waiting_expired", "waiting_expired"
                    )
                return

            if (
                req.state is State.GRANTED
                and req.lease_deadline_mono is not None
                and mono >= req.lease_deadline_mono
            ):
                self._finish_locked(req, State.EXPIRED, "lease_expired", "lease_expired")
                return

            if (
                req.state is State.PAUSED
                and req.paused_at is not None
                and wall - req.paused_at >= self.cfg["paused_max_seconds"]
            ):
                if self.cfg.get("auto_resume_paused", True):
                    # The human took over and then went quiet. Wait for a
                    # clear idle window, then let the agent continue.
                    if (
                        user_idle_seconds is not None
                        and user_idle_seconds >= self.cfg["auto_grant_idle_seconds"]
                    ):
                        self._resume_locked(req, by="timeout")
                else:
                    self._finish_locked(
                        req, State.EXPIRED, "paused_expired", "paused_expired"
                    )

    # ---------------------------------------------------------------- helpers
    def _grant_locked(self, req: Request, decision: str, by: str) -> None:
        mono, wall = self._now()
        grace = max(0.0, float(self.cfg["grace_seconds"]))
        req.state = State.GRANTED
        req.decision = decision
        req.decided_at = wall
        req.countdown_paused_mono = None
        req.granted_mono = mono
        req.start_after_mono = mono + grace
        req.start_after = wall + grace
        req.granted_scopes = list(req.scopes)
        req.timeout_granted = decision in {
            "timeout",
            "timeout_idle",
            "waiting_timeout",
            "pause_timeout",
        }
        lease_seconds = max(0.0, float(self.cfg["lease_seconds"]))
        if lease_seconds <= 0:
            # Unlimited: the human can always revoke; the agent should release.
            req.lease_deadline_mono = None
            req.lease_expires_at = None
        else:
            base = max(mono, req.start_after_mono)
            deadline = base + lease_seconds
            if self.cfg["max_lease_seconds"] > 0:
                deadline = min(deadline, req.granted_mono + self.cfg["max_lease_seconds"])
            req.lease_deadline_mono = deadline
            req.lease_expires_at = wall + (deadline - mono)
        req.last_renew_mono = mono
        event = "timeout_granted" if req.timeout_granted else "granted"
        self._emit(event, req, by=by)

    def _finish_locked(
        self, req: Request, state: State, decision: str, event: str, emit: bool = True
    ) -> None:
        mono, wall = self._now()
        req.state = state
        req.decision = decision
        req.decided_at = wall
        req.countdown_paused_mono = None
        req.lease_deadline_mono = None
        req.lease_expires_at = None
        req.paused_at = None
        req.paused_remaining = None
        self._active_id = None
        if emit:
            self._emit(event, req)
        else:
            # Callers using emit=False still change the state; a blocked long
            # poll must not wait for the next tick to notice.
            self._cond.notify_all()

    # --------------------------------------------------------------- notices
    NOTICE_KINDS = ("done", "question", "action", "info")

    def notice(
        self,
        text: str = "本轮完成",
        kind: str = "action",
        title: str = "",
        duration: float | None = None,
        level: str = "normal",
        sound: bool = True,
        requester: str = "",
        request_id: str = "",
        at: str | None = None,
    ) -> dict[str, Any]:
        """The one way to tell the human something that is *not* a desktop grab.

        Every agent message that is not a consent request lands here:

        * ``done``      "this round is finished" (also frees the caller's claim)
        * ``question``  "I need an answer from you"
        * ``action``    "please do this thing for me"
        * ``info``      quiet progress chatter (no card, no chime by default)

        A ``done`` notice still cleans up the caller's own claim: an agent that
        forgets to ``release`` must not leave a zombie grant behind. The cleanup
        is scoped like ``turn_complete`` always was — an explicit ``request_id``
        wins, otherwise the ``requester`` name has to match — so agent B's
        "done" can never clear agent A's claim.
        """
        kind = str(kind or "action").strip().lower()
        if kind not in self.NOTICE_KINDS:
            kind = "action"
        with self._lock:
            released = False
            if kind == "done":
                req = self._active_locked()
                if req is not None and self._owned_by(req, requester, request_id):
                    if req.state in (State.PENDING, State.WAITING):
                        self._finish_locked(
                            req, State.DENIED, "notice_done", "cancelled", emit=False
                        )
                        released = True
                    elif req.state in (State.GRANTED, State.PAUSED):
                        self._finish_locked(
                            req, State.RELEASED, "released:notice_done", "released",
                            emit=False,
                        )
                        released = True
            event = self._emit(
                "notice",
                None,
                text=str(text)[:400] or "本轮完成",
                kind=kind,
                title=str(title)[:40],
                duration=None if duration is None else max(0.0, float(duration)),
                level=str(level or "normal")[:16],
                sound=bool(sound),
                requester=str(requester or "")[:64],
                at=at or _iso(self._wall()),
                released=released,
            )
            return {
                "ok": True,
                "kind": kind,
                "released": released,
                "at": event["at"],
            }

    def notify(self, text: str, duration: float = 5.0, level: str = "info") -> None:
        """Deprecated: progress chatter. Same path, ``info`` kind, no chime."""
        self.notice(text, kind="info", duration=duration, level=level, sound=False)

    def turn_complete(
        self,
        text: str = "本轮完成",
        at: str | None = None,
        requester: str = "",
        request_id: str = "",
    ) -> None:
        """Deprecated alias of ``notice(kind="done")``."""
        self.notice(
            text,
            kind="done",
            at=at,
            requester=requester,
            request_id=request_id,
        )

    @staticmethod
    def _owned_by(req: Request, requester: str, request_id: str) -> bool:
        if request_id:
            return req.id == request_id
        if not requester:
            return True
        return req.requester == requester

