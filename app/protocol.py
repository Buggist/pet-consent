"""Local HTTP API for petctl / other agents.

Binds 127.0.0.1 only, requires a bearer token stored in data/token, and writes
the actual port to data/runtime.json so the CLI can find us.

Routes: /v1/requests, /v1/requests/{id}, /v1/requests/{id}/wait (long poll),
(renew|release|cancel|revoke), /v1/state, /v1/notice (the single "tell the human"
entry point; /v1/turn-complete and /v1/messages are deprecated aliases of it),
/v1/dnd, /v1/shot, and the debug decision endpoint only when DSHPET_DEBUG=1.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .config import RUNTIME_PATH, Config
from .state_machine import (
    BusyError,
    DndError,
    NotFoundError,
    StateMachine,
)

logger = logging.getLogger(__name__)

DEBUG_API = os.environ.get("DSHPET_DEBUG") == "1"

REQUEST_RE = re.compile(r"^/v1/requests/([^/]+)$")
WAIT_RE = re.compile(r"^/v1/requests/([^/]+)/wait$")
ACTION_RE = re.compile(r"^/v1/requests/([^/]+)/(renew|release|cancel|revoke)$")

BUSY_STATE_TEXT = {
    "pending": "正在等我确认",
    "waiting": "等待交接",
    "granted": "占用中",
    "paused": "已暂停",
}


def _port_in_use(host: str, port: int) -> bool:
    """Is something already listening there?

    Windows' SO_REUSEADDR lets a second socket bind a port that is already
    bound, so ``HTTPServer`` would happily "succeed" on 38471 next to a running
    pet and the fixed +1..+9 fallback would never trigger. Ask before binding.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(0.2)
    try:
        return probe.connect_ex((host, port)) == 0
    except OSError:
        return False
    finally:
        probe.close()


class ApiServer:
    def __init__(
        self,
        machine: StateMachine,
        config: Config | dict[str, Any],
        token: str,
        host: str = "127.0.0.1",
        port: int | None = None,
        on_shot: Any = None,
    ):
        self.machine = machine
        self.config = config
        self.token = token
        self.on_shot = on_shot
        self.host = host
        self.port = int(port or (config["port"] if isinstance(config, Config) else config.get("port", 38471)))
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> int:
        if self.httpd is not None:
            return self.port
        handler = _make_handler()
        last_error: Exception | None = None
        for candidate in range(self.port, self.port + 10):
            if _port_in_use(self.host, candidate):
                logger.warning("api port %s is taken, trying the next one", candidate)
                continue
            try:
                httpd = ThreadingHTTPServer((self.host, candidate), handler)
            except OSError as exc:
                last_error = exc
                continue
            httpd.daemon_threads = True
            httpd.api = self  # type: ignore[attr-defined]
            self.httpd = httpd
            self.port = candidate
            break
        if self.httpd is None:
            raise RuntimeError(f"cannot bind local API port: {last_error}")
        RUNTIME_PATH.parent.mkdir(parents=True, exist_ok=True)
        RUNTIME_PATH.write_text(
            json.dumps(
                {
                    "port": self.port,
                    "pid": os.getpid(),
                    "token_file": str(RUNTIME_PATH.parent / "token"),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, name="DSHPetApi", daemon=True
        )
        self.thread.start()
        logger.info("local API listening on http://%s:%s", self.host, self.port)
        return self.port

    def stop(self) -> None:
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            finally:
                self.httpd = None
        try:
            if RUNTIME_PATH.exists():
                data = json.loads(RUNTIME_PATH.read_text(encoding="utf-8"))
                if int(data.get("pid", -1)) == os.getpid():
                    RUNTIME_PATH.unlink(missing_ok=True)
        except Exception:
            logger.debug("runtime cleanup failed", exc_info=True)


def _make_handler():
    class Handler(BaseHTTPRequestHandler):
        server_version = "DSHPetConsent/0.1"
        protocol_version = "HTTP/1.1"

        @property
        def api(self) -> ApiServer:
            return self.server.api  # type: ignore[attr-defined]

        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
            logger.debug("api %s - %s", self.address_string(), fmt % args)

        # ------------------------------------------------------------- helpers
        def _send(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _auth(self) -> bool:
            header = self.headers.get("Authorization", "")
            expected = f"Bearer {self.api.token}"
            if not secrets.compare_digest(header, expected):
                self._send(401, {"error": "unauthorized"})
                return False
            return True

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def _error(self, exc: Exception) -> None:
            if isinstance(exc, BusyError):
                self._send(409, self._busy_payload(exc))
            elif isinstance(exc, DndError):
                self._send(423, {"error": "dnd"})
            elif isinstance(exc, NotFoundError):
                self._send(404, {"error": "not_found"})
            elif isinstance(exc, (ValueError, TypeError)):
                self._send(400, {"error": "bad_request", "detail": str(exc)})
            else:
                logger.exception("api error")
                self._send(500, {"error": "internal"})

        def _busy_payload(self, exc: BusyError) -> dict[str, Any]:
            """Tell the other agent who is holding the desktop, not just "busy"."""
            payload: dict[str, Any] = {
                "error": "busy",
                "active_request_id": exc.active_id,
                "message": "当前前台正被其它 agent 占用，请稍后再申请",
            }
            try:
                active = self.api.machine.request_dict(exc.active_id)
            except Exception:  # noqa: BLE001
                return payload
            holder = str(active.get("requester") or "其它 agent")
            state = str(active.get("state") or "")
            payload.update(
                {
                    "active_requester": holder,
                    "active_reason": active.get("reason"),
                    "active_state": state,
                    "active_elapsed_seconds": active.get("elapsed_seconds"),
                    "message": (
                        f"当前前台正被 {holder} 占用（{BUSY_STATE_TEXT.get(state, state)}），"
                        "请稍后再申请"
                    ),
                }
            )
            return payload

        def _debug_decision(self, body: dict[str, Any]) -> None:
            """Development-only helper used by UI tests; disabled unless DSHPET_DEBUG=1."""
            action = str(body.get("action", ""))
            rid = body.get("request_id")
            active = self.api.machine.active()
            if not rid and active is not None:
                rid = active.id
            if not rid:
                self._send(400, {"error": "no active request"})
                return
            machine = self.api.machine
            if action == "accept":
                machine.accept(str(rid), "debug")
            elif action == "defer":
                machine.defer(str(rid))
            elif action == "deny":
                machine.deny(str(rid), "debug")
            elif action == "pause":
                machine.pause(str(rid), "debug")
            elif action == "resume":
                machine.resume(str(rid))
            elif action == "release":
                machine.release(str(rid))
            elif action == "revoke":
                machine.revoke(str(rid), "debug")
            else:
                self._send(400, {"error": "unknown action"})
                return
            self._send(200, machine.snapshot())

        # ------------------------------------------------------------------ GET
        def do_GET(self) -> None:  # noqa: N802
            if not self._auth():
                return
            path = urllib.parse.urlparse(self.path).path
            try:
                if path == "/v1/health":
                    self._send(200, {"ok": True, "port": self.api.port})
                    return
                if path == "/v1/state":
                    self._send(200, self.api.machine.snapshot())
                    return
                match = WAIT_RE.match(path)
                if match:
                    query = urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query
                    )
                    try:
                        seconds = float((query.get("timeout") or ["45"])[0])
                    except (TypeError, ValueError):
                        seconds = 45.0
                    seconds = max(0.0, min(120.0, seconds))
                    payload, timed_out = self.api.machine.wait_until_not_granted(
                        match.group(1), seconds
                    )
                    payload["long_poll_seconds"] = round(seconds, 1)
                    payload["long_poll_timed_out"] = timed_out
                    self._send(200, payload)
                    return
                match = REQUEST_RE.match(path)
                if match:
                    self._send(200, self.api.machine.request_dict(match.group(1)))
                    return
                self._send(404, {"error": "not_found"})
            except Exception as exc:  # noqa: BLE001
                self._error(exc)

        # ----------------------------------------------------------------- POST
        def do_POST(self) -> None:  # noqa: N802
            if not self._auth():
                return
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._body()
                if path == "/v1/requests":
                    scopes = body.get("scopes") or ["mouse", "keyboard"]
                    if isinstance(scopes, str):
                        scopes = [s.strip() for s in scopes.split(",") if s.strip()]
                    req = self.api.machine.request(
                        requester=str(body.get("requester", "unknown")),
                        reason=str(body.get("reason", "")),
                        scopes=list(scopes),
                        eta_seconds=int(body.get("eta_seconds", 120)),
                        urgency=str(body.get("urgency", "normal")),
                        timeout_seconds=body.get("timeout_seconds"),
                    )
                    self._send(201, self.api.machine.request_dict(req.id))
                    return
                match = ACTION_RE.match(path)
                if match:
                    rid, action = match.group(1), match.group(2)
                    if action == "renew":
                        self._send(200, self.api.machine.renew(rid))
                    elif action == "release":
                        self.api.machine.release(rid)
                        self._send(200, self.api.machine.request_dict(rid))
                    elif action == "cancel":
                        self.api.machine.cancel(rid, "requester")
                        self._send(200, self.api.machine.request_dict(rid))
                    else:
                        self.api.machine.revoke(rid, "api")
                        self._send(200, self.api.machine.request_dict(rid))
                    return
                if path == "/v1/notice":
                    payload = self.api.machine.notice(
                        text=str(body.get("text", "")),
                        kind=str(body.get("kind", "action")),
                        title=str(body.get("title", "")),
                        duration=body.get("duration"),
                        level=str(body.get("level", "normal")),
                        sound=bool(body.get("sound", True)),
                        requester=str(body.get("requester") or ""),
                        request_id=str(body.get("request_id") or ""),
                        at=body.get("at"),
                    )
                    self._send(200, payload)
                    return
                if path == "/v1/messages":
                    # Deprecated alias: progress chatter, no card and no chime.
                    self.api.machine.notice(
                        text=str(body.get("text", "")),
                        kind="info",
                        duration=float(body.get("duration", 5)),
                        level=str(body.get("level", "info")),
                        sound=bool(body.get("sound", False)),
                    )
                    self._send(200, {"ok": True})
                    return
                if path == "/v1/turn-complete":
                    # Deprecated alias of notice(kind="done").
                    self.api.machine.notice(
                        text=str(body.get("text", "本轮完成")),
                        kind="done",
                        at=body.get("at"),
                        requester=str(body.get("requester") or ""),
                        request_id=str(body.get("request_id") or ""),
                    )
                    self._send(200, self.api.machine.snapshot())
                    return
                if path == "/v1/dnd":
                    self.api.machine.set_dnd(float(body.get("minutes", 30)))
                    self._send(200, {"ok": True, "dnd": self.api.machine.is_dnd()})
                    return
                if path == "/v1/shot":
                    if self.api.on_shot is None:
                        self._send(501, {"error": "screenshot_unavailable"})
                        return
                    try:
                        payload = self.api.on_shot(
                            mode=str(body.get("mode", "full")),
                            region=body.get("region"),
                            out=body.get("out"),
                            max_width=int(body.get("max_width", 0) or 0),
                        )
                    except (TimeoutError, RuntimeError, ValueError) as exc:
                        self._send(400, {"error": "shot_failed", "detail": str(exc)})
                        return
                    self._send(200, payload)
                    return
                if path == "/v1/debug/decision":
                    if not DEBUG_API:
                        self._send(404, {"error": "not_found"})
                        return
                    self._debug_decision(body)
                    return
                self._send(404, {"error": "not_found"})
            except Exception as exc:  # noqa: BLE001
                self._error(exc)

    return Handler
