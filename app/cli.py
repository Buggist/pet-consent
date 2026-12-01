"""petctl: CLI for the desktop pet consent gate.

Exit codes
----------
0   granted (may include timeout_granted)
10  denied by the human
11  CLI gave up waiting (request may still be pending)
12  revoked / expired / released / paused
13  error, pet not running, or API failure
14  busy / do-not-disturb

``check`` and ``watch`` reuse the same vocabulary: 0 = the grant is still
yours, 12 = it is not (stop), 11 = watch hit its own time limit.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from . import agent_text
from .agent_prompt import build_prompt
from .config import ROOT, Config

EXIT_OK = 0
EXIT_DENIED = 10
EXIT_WAITING = 11
EXIT_REVOKED = 12
EXIT_ERROR = 13
EXIT_BUSY = 14


class ApiError(RuntimeError):
    def __init__(self, status: int, payload: dict[str, Any]):
        super().__init__(str(payload))
        self.status = status
        self.payload = payload


def _candidate_data_dirs() -> list[Path]:
    """Every place the pet could have put its token, newest runtime first.

    The app and petctl can disagree on the data dir when only one of them is
    allowed to write AppData (security software sometimes blocks unknown
    executables but not python), so look at all candidates instead of trusting
    a single computed path.
    """
    dirs: list[Path] = []
    override = os.environ.get("DSHPET_DATA_DIR")
    if override:
        dirs.append(Path(override).expanduser())
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        dirs.append(Path(base) / "DSHPetConsent")
    dirs.append(ROOT / "data")
    # The packaged build falls back to a data dir next to its exe.
    dirs.append(ROOT / "dist" / "DSHPetConsent" / "data")
    ordered: list[tuple[float, Path]] = []
    for index, directory in enumerate(dirs):
        runtime = directory / "runtime.json"
        try:
            stamp = runtime.stat().st_mtime
        except OSError:
            stamp = -1.0
        ordered.append((stamp, index, directory))  # type: ignore[arg-type]
    ordered.sort(key=lambda item: (item[0], -item[1]), reverse=True)
    return [item[2] for item in ordered]


def _endpoint() -> tuple[str, str]:
    cfg = Config()
    default_port = int(cfg["port"])
    for directory in _candidate_data_dirs():
        token_path = directory / "token"
        if not token_path.exists():
            continue
        try:
            token = token_path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if not token:
            continue
        port = default_port
        runtime_path = directory / "runtime.json"
        if runtime_path.exists():
            try:
                runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
                port = int(runtime.get("port", port))
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        return f"http://127.0.0.1:{port}", token
    raise ApiError(0, {"error": "desktop pet is not running (token file missing)"})


def _api(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 5.0) -> dict[str, Any]:
    base, token = _endpoint()
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise ApiError(0, {"error": "invalid API response"})
            return payload
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"error": raw or exc.reason}
        raise ApiError(exc.code, payload) from exc
    except urllib.error.URLError as exc:
        raise ApiError(0, {"error": f"cannot reach desktop pet: {exc.reason}"}) from exc


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _session_suffix() -> str:
    """Short, stable name for the DSH session this call runs inside.

    Two DSH sessions on one desktop would both call themselves "dsh", and then
    ``release`` / ``done`` / ``check`` cannot tell whose claim it is — agent B
    could release agent A's grant mid-task. Deriving a per-session suffix fixes
    that without asking anyone to remember a flag.
    """
    session = os.environ.get("DSH_SESSION_ID", "").strip()
    if not session:
        return ""
    if session.startswith("session-"):
        session = session[len("session-") :]
    return session.split("-", 1)[0][:8]


def _requester(args: argparse.Namespace) -> str:
    """Explicit flag > DSHPET_AGENT > this DSH session > a generic name."""
    explicit = getattr(args, "requester", None)
    if explicit:
        return str(explicit)
    named = os.environ.get("DSHPET_AGENT", "").strip()
    if named:
        return named
    suffix = _session_suffix()
    return f"dsh:{suffix}" if suffix else "dsh"


def _scopes(text: str | None) -> list[str]:
    if not text:
        return ["mouse", "keyboard", "foreground"]
    return [item.strip() for item in text.split(",") if item.strip()]


def _fail(
    exc: ApiError,
    *,
    requester: str | None = None,
    json_output: bool = False,
) -> int:
    payload = {"ok": False, **exc.payload, "http_status": exc.status}
    if json_output:
        _print_json(payload)
    if exc.status == 409:
        active = {
            "id": exc.payload.get("active_request_id") or "",
            "requester": exc.payload.get("active_requester") or "",
            "state": exc.payload.get("active_state") or "",
            "elapsed_seconds": exc.payload.get("active_elapsed_seconds"),
        }
        mine = bool(requester) and active["requester"] == requester
        if not json_output:
            print(agent_text.busy(active, mine=mine))
        return EXIT_BUSY
    if exc.status == 423:
        if not json_output:
            print(agent_text.dnd())
        return EXIT_BUSY
    if exc.status == 0:
        if not json_output:
            print(agent_text.pet_down(str(exc.payload.get("error", ""))))
        return EXIT_ERROR
    if not json_output:
        detail = str(exc.payload.get("detail") or exc.payload.get("error") or "")
        print(agent_text.generic_error(detail))
    return EXIT_ERROR


def _wait_until_start(start_after: str | None) -> None:
    if not start_after:
        return
    try:
        target = datetime.fromisoformat(start_after).timestamp()
    except (ValueError, TypeError):
        return
    delay = target - time.time()
    if delay > 0:
        time.sleep(min(delay, 15.0))


def cmd_ask(args: argparse.Namespace) -> int:
    requester = _requester(args)
    json_output = getattr(args, "json", False)
    body = {
        "requester": requester,
        "reason": args.reason,
        "scopes": _scopes(args.scope),
        "eta_seconds": args.eta,
        "urgency": args.urgency,
    }
    if args.timeout is not None:
        body["timeout_seconds"] = args.timeout
    try:
        created = _api("POST", "/v1/requests", body)
    except ApiError as exc:
        return _fail(exc, requester=requester, json_output=json_output)

    request_id = created["id"]
    if args.no_wait:
        if json_output:
            _print_json(created)
        else:
            print(f"📨 申请已发出（{request_id}），正在等我确认。")
        return EXIT_OK

    if not json_output:
        print(f"📨 申请已发出（{request_id}），正在等我确认…", file=sys.stderr)

    deadline = time.monotonic() + args.max_wait
    while time.monotonic() < deadline:
        try:
            state = _api("GET", f"/v1/requests/{request_id}")
        except ApiError as exc:
            return _fail(exc, requester=requester, json_output=json_output)
        value = state.get("state")
        if value == "granted":
            _wait_until_start(state.get("start_after"))
            # A revoke may have landed during the grace period.
            try:
                final = _api("GET", f"/v1/requests/{request_id}")
            except ApiError:
                final = state
            if final.get("state") == "granted":
                if json_output:
                    _print_json(final)
                else:
                    print(agent_text.granted(requester))
                return EXIT_OK
            state, value = final, final.get("state")
        if value == "denied":
            if json_output:
                _print_json(state)
            else:
                print(agent_text.denied())
            return EXIT_DENIED
        if value in ("revoked", "expired", "released"):
            if json_output:
                _print_json(state)
            else:
                print(agent_text.revoked(str(value)))
            return EXIT_REVOKED
        time.sleep(0.2)

    if json_output:
        _print_json(
            {
                "ok": False,
                "error": "cli wait timeout",
                "request_id": request_id,
                "state": None,
            }
        )
    else:
        print(agent_text.waiting_timeout(request_id))
    try:
        _api("POST", f"/v1/requests/{request_id}/cancel", {})
    except ApiError:
        pass
    return EXIT_WAITING


def cmd_shot(args: argparse.Namespace) -> int:
    mode = args.mode
    if args.region and mode == "full":
        mode = "region"
    body: dict[str, Any] = {"mode": mode}
    if args.region:
        try:
            numbers = [int(value) for value in re.split(r"[,\s]+", args.region.strip()) if value]
        except ValueError:
            numbers = []
        if len(numbers) != 4:
            _print_json({"ok": False, "error": "region 需要 x,y,w,h 四个整数"})
            return EXIT_ERROR
        body["region"] = numbers
    if args.out:
        body["out"] = args.out
    if args.max_width:
        body["max_width"] = args.max_width
    try:
        payload = _api("POST", "/v1/shot", body, timeout=20)
    except ApiError as exc:
        return _fail(exc, json_output=args.json)
    if args.json:
        _print_json(payload)
    else:
        print(payload.get("path", ""))
    return EXIT_OK


def cmd_renew(args: argparse.Namespace) -> int:
    try:
        state = _api("POST", f"/v1/requests/{args.id}/renew", {})
    except ApiError as exc:
        return _fail(exc)
    _print_json(state)
    return EXIT_OK if state.get("state") == "granted" else EXIT_REVOKED


def cmd_release(args: argparse.Namespace) -> int:
    requester = _requester(args)
    json_output = getattr(args, "json", False)
    request_id = getattr(args, "id", None)
    try:
        if not request_id:
            snapshot = _api("GET", "/v1/state")
            active = snapshot.get("active") or {}
            if not active:
                print(agent_text.not_holding(requester))
                return EXIT_OK
            owner = str(active.get("requester") or "")
            if owner and owner != requester:
                print(agent_text.not_yours(owner))
                return EXIT_BUSY
            request_id = active.get("id")
        state = _api("POST", f"/v1/requests/{request_id}/release", {})
    except ApiError as exc:
        return _fail(exc, requester=requester, json_output=json_output)
    if json_output:
        _print_json(state)
    elif str(state.get("state")) in ("released", "denied", "cancelled", "revoked", "expired"):
        print(agent_text.released())
    else:
        print(agent_text.release_failed(str(state.get("state") or "unknown")))
    return EXIT_OK


def cmd_check(args: argparse.Namespace) -> int:
    """Am I still allowed to touch the interface right now?

    Exit 0 = yes, keep going. 12 = no (revoked / released / expired / paused),
    stop and re-ask. 14 = someone else holds it.
    """
    requester = _requester(args)
    json_output = getattr(args, "json", False)
    request_id = getattr(args, "id", None)
    try:
        if request_id:
            data = _api("GET", f"/v1/requests/{request_id}")
        else:
            snapshot = _api("GET", "/v1/state")
            data = dict(snapshot.get("active") or {})
    except ApiError as exc:
        return _fail(exc, requester=requester, json_output=json_output)

    state = str(data.get("state") or "")
    owner = str(data.get("requester") or "")
    mine = not owner or owner == requester
    if state == "granted" and mine:
        if json_output:
            _print_json({"ok": True, **data})
        else:
            print(agent_text.check_ok(data.get("elapsed_seconds")))
        return EXIT_OK
    if json_output:
        _print_json({"ok": False, "state": state or "idle", **data})
        return EXIT_REVOKED
    if not data:
        print(agent_text.check_idle(requester))
    elif owner and not mine:
        print(agent_text.not_yours(owner))
        return EXIT_BUSY
    elif state in ("pending", "waiting"):
        print(agent_text.not_yet())
    elif state == "paused":
        print(agent_text.paused())
    else:
        print(agent_text.revoked(state))
    return EXIT_REVOKED


def cmd_watch(args: argparse.Namespace) -> int:
    """Block until the grant stops being granted, then say what to do next.

    Meant to run as a background job: the human's revoke wakes the server-side
    long poll immediately, so the agent learns about the takeover right away
    instead of at the next thing it happens to try.
    """
    requester = _requester(args)
    json_output = getattr(args, "json", False)
    request_id = getattr(args, "id", None)
    poll = max(1.0, min(120.0, float(args.poll)))
    total = float(args.timeout)
    deadline = time.monotonic() + total if total > 0 else None

    if not request_id:
        try:
            snapshot = _api("GET", "/v1/state")
        except ApiError as exc:
            return _fail(exc, requester=requester, json_output=json_output)
        active = dict(snapshot.get("active") or {})
        if not active:
            if json_output:
                _print_json({"ok": False, "reason": "not_holding", "state": "idle"})
            else:
                print(agent_text.check_idle(requester))
            return EXIT_OK
        owner = str(active.get("requester") or "")
        if owner and owner != requester:
            if json_output:
                _print_json({"ok": False, "reason": "not_yours", **active})
            else:
                print(agent_text.not_yours(owner))
            return EXIT_BUSY
        if str(active.get("state") or "") in ("pending", "waiting"):
            if json_output:
                _print_json({"ok": False, "reason": "not_granted_yet", **active})
            else:
                print(agent_text.not_yet())
            return EXIT_REVOKED
        request_id = str(active.get("id") or "")

    while True:
        try:
            payload = _api(
                "GET",
                f"/v1/requests/{request_id}/wait?timeout={poll:g}",
                timeout=poll + 15,
            )
        except ApiError as exc:
            return _fail(exc, requester=requester, json_output=json_output)
        state = str(payload.get("state") or "")
        if state != "granted":
            if json_output:
                _print_json(payload)
            elif state == "paused":
                print(agent_text.paused())
            else:
                print(agent_text.revoked(state))
            return EXIT_REVOKED
        if deadline is not None and time.monotonic() >= deadline:
            if json_output:
                _print_json({**payload, "ok": False, "error": "watch timeout"})
            else:
                print(agent_text.watch_timeout())
            return EXIT_WAITING


def cmd_revoke(args: argparse.Namespace) -> int:
    rid = args.id
    try:
        if not rid:
            snapshot = _api("GET", "/v1/state")
            active = snapshot.get("active") or {}
            rid = active.get("id")
        if not rid:
            _print_json({"ok": False, "error": "no active request"})
            return EXIT_ERROR
        state = _api("POST", f"/v1/requests/{rid}/revoke", {})
    except ApiError as exc:
        return _fail(exc)
    _print_json(state)
    return EXIT_OK


def cmd_status(_args: argparse.Namespace) -> int:
    try:
        _print_json(_api("GET", "/v1/state"))
        return EXIT_OK
    except ApiError as exc:
        return _fail(exc)


def cmd_notice(args: argparse.Namespace) -> int:
    """The single "tell the human" call for everything that is not a desktop grab."""
    requester = _requester(args)
    json_output = getattr(args, "json", False)
    kind = str(getattr(args, "kind", "action") or "action").lower()
    body: dict[str, Any] = {
        "text": args.text,
        "kind": kind,
        "requester": requester,
        "sound": not getattr(args, "silent", False),
    }
    if getattr(args, "title", ""):
        body["title"] = args.title
    if getattr(args, "duration", None) is not None:
        body["duration"] = args.duration
    if getattr(args, "level", None):
        body["level"] = args.level
    if getattr(args, "id", None):
        body["request_id"] = args.id
    if getattr(args, "at", None):
        body["at"] = args.at
    try:
        payload = _api("POST", "/v1/notice", body)
    except ApiError as exc:
        if json_output:
            return _fail(exc, requester=requester, json_output=True)
        detail = str(exc.payload.get("detail") or exc.payload.get("error") or "")
        print(agent_text.notice_failed(detail))
        return EXIT_ERROR
    if json_output:
        _print_json(payload)
    else:
        print(agent_text.notice_sent(str(payload.get("kind") or kind), bool(payload.get("released"))))
    return EXIT_OK


def cmd_done(args: argparse.Namespace) -> int:
    """Deprecated name for ``notice --kind done`` (keeps --at/--id)."""
    args.kind = "done"
    return cmd_notice(args)


def cmd_notify(args: argparse.Namespace) -> int:
    """Deprecated name for ``notice --kind info --silent`` (progress chatter)."""
    args.kind = "info"
    args.silent = True
    args.title = ""
    args.id = None
    args.at = None
    return cmd_notice(args)


def cmd_prompt(_args: argparse.Namespace) -> int:
    print(build_prompt())
    return EXIT_OK


def cmd_dnd(args: argparse.Namespace) -> int:
    try:
        _print_json(_api("POST", "/v1/dnd", {"minutes": args.minutes}))
        return EXIT_OK
    except ApiError as exc:
        return _fail(exc)


def cmd_demo(args: argparse.Namespace) -> int:
    args.reason = args.reason or "演示：整理下载文件夹（不会真的操作文件）"
    args.scope = "mouse,keyboard"
    args.eta = 120
    args.urgency = "normal"
    return cmd_ask(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="petctl", description="桌宠电脑占用授权 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    ask = sub.add_parser("ask", help="请求借用电脑（阻塞等待我的选择）")
    ask.add_argument("--reason", required=True, help="给我看的事由")
    ask.add_argument("--scope", default=None, help="默认就是鼠标+键盘+前台，一般不用传")
    ask.add_argument("--eta", type=int, default=120, help="预计占用秒数（只用于显示）")
    ask.add_argument("--timeout", type=int, default=None, help="本次弹窗等待秒数（默认用配置）")
    ask.add_argument("--requester", default=None, help="你的名字，多 agent 时用于区分（默认 dsh）")
    ask.add_argument("--urgency", default="normal", help="normal/urgent")
    ask.add_argument("--max-wait", type=int, default=1200, help="CLI 最长等待秒数")
    ask.add_argument("--no-wait", action="store_true", help="只创建请求，不等待结果")
    ask.add_argument("--json", action="store_true", help="输出完整 JSON（机器用）")
    ask.set_defaults(func=cmd_ask)

    notice = sub.add_parser(
        "notice", help="通知用户（不占前台）：干完了/要她回答/要她动手，都会响提示音"
    )
    notice.add_argument("--text", required=True, help="要跟她说的话")
    notice.add_argument(
        "--kind",
        default="action",
        choices=("done", "question", "action", "info"),
        help="done=干完了 / question=要她回答 / action=要她动手 / info=安静播报",
    )
    notice.add_argument("--title", default="", help="可选短标题")
    notice.add_argument(
        "--duration",
        type=float,
        default=None,
        help="几秒后自动消失；默认一直留到她点掉",
    )
    notice.add_argument("--silent", action="store_true", help="不响提示音（只在刷进度时用）")
    notice.add_argument("--level", default="normal")
    notice.add_argument("--requester", default=None, help="你的 agent 名字")
    notice.add_argument("--id", default=None, help="指定请求 id；done 用它精确释放自己那笔")
    notice.add_argument("--at", default=None)
    notice.add_argument("--json", action="store_true", help="输出完整 JSON")
    notice.set_defaults(func=cmd_notice)

    done = sub.add_parser("done", help="= notice --kind done（旧名字，保留）")
    done.add_argument("--text", default="本轮完成")
    done.add_argument("--at", default=None, help="ISO 时间，默认由桌宠取当前时间")
    done.add_argument("--requester", default=None, help="你的 agent 名字，只清理自己的占用")
    done.add_argument("--id", default=None, help="指定要清理的请求 id（优先于 requester）")
    done.add_argument("--json", action="store_true", help="输出完整 JSON")
    done.set_defaults(func=cmd_done)

    renew = sub.add_parser("renew", help="续租；每步操作前调用")
    renew.add_argument("--id", required=True)
    renew.set_defaults(func=cmd_renew)

    release = sub.add_parser("release", help="归还电脑（不传 --id 就还你自己的）")
    release.add_argument("--id", default=None, help="指定请求 id；默认归还当前持有者的")
    release.add_argument("--requester", default=None, help="你的 agent 名字，用来确认是你的占用")
    release.add_argument("--json", action="store_true", help="输出完整 JSON")
    release.set_defaults(func=cmd_release)

    revoke = sub.add_parser("revoke", help="收回占用（也可不传 --id）")
    revoke.add_argument("--id", default=None)
    revoke.set_defaults(func=cmd_revoke)

    check = sub.add_parser("check", help="确认自己还持有授权（0=可以继续，12=已收回）")
    check.add_argument("--id", default=None, help="指定请求 id；默认看当前占用")
    check.add_argument("--requester", default=None, help="你的 agent 名字")
    check.add_argument("--json", action="store_true", help="输出完整 JSON")
    check.set_defaults(func=cmd_check)

    watch = sub.add_parser("watch", help="后台挂起，授权一被收回就立刻返回")
    watch.add_argument("--id", default=None, help="指定请求 id；默认看当前占用")
    watch.add_argument("--requester", default=None, help="你的 agent 名字")
    watch.add_argument("--poll", type=float, default=45, help="单次长轮询秒数（默认 45）")
    watch.add_argument(
        "--timeout", type=float, default=3600, help="总共等多久（秒，0=不限）"
    )
    watch.add_argument("--json", action="store_true", help="输出完整 JSON")
    watch.set_defaults(func=cmd_watch)

    status = sub.add_parser("status", help="查看当前状态")
    status.set_defaults(func=cmd_status)

    shot = sub.add_parser("shot", help="截屏并把 PNG 路径打印出来（不需要授权）")
    shot.add_argument("--mode", default="full", choices=("full", "window", "region"))
    shot.add_argument("--region", default=None, help="x,y,w,h（逻辑像素，配合 --mode region）")
    shot.add_argument("--out", default=None, help="保存路径；默认存到 data/shots/日期/")
    shot.add_argument("--max-width", type=int, default=0, help="超过该宽度时等比缩小")
    shot.add_argument("--json", action="store_true", help="输出完整 JSON")
    shot.set_defaults(func=cmd_shot)

    notify = sub.add_parser("notify", help="= notice --kind info（旧名字，安静播报）")
    notify.add_argument("--text", required=True)
    notify.add_argument("--duration", type=float, default=5)
    notify.add_argument("--level", default="info")
    notify.add_argument("--requester", default=None)
    notify.set_defaults(func=cmd_notify)

    dnd = sub.add_parser("dnd", help="勿扰模式")
    dnd.add_argument("--minutes", type=float, default=30)
    dnd.set_defaults(func=cmd_dnd)

    prompt = sub.add_parser("prompt", help="打印桌宠使用协议提示词（可整段粘给别的 agent）")
    prompt.set_defaults(func=cmd_prompt)

    demo = sub.add_parser("demo", help="发一个演示请求")
    demo.add_argument("--reason", default="")
    demo.add_argument("--max-wait", type=int, default=600)
    demo.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    # Keep JSON and Chinese output UTF-8 even on a GBK console.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ApiError as exc:
        return _fail(exc)
    except KeyboardInterrupt:
        print("\n[petctl] 已中断", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
