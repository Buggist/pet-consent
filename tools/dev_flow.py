#!/usr/bin/env python3
"""Drive the running pet through every UI state and save screenshots.

Development helper only; requires the app to be started with DSHPET_DEBUG=1.
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

from PIL import ImageGrab

from app.config import DATA_DIR

ROOT = Path(__file__).resolve().parents[1]
SHOT_DIR = ROOT / "data"
SHOT_DIR.mkdir(parents=True, exist_ok=True)


def _endpoint() -> tuple[int, str]:
    runtime = json.loads((DATA_DIR / "runtime.json").read_text(encoding="utf-8"))
    token = (DATA_DIR / "token").read_text(encoding="utf-8").strip()
    return int(runtime["port"]), token


PORT, TOKEN = _endpoint()


def api(method: str, path: str, body: dict | None = None, timeout: float = 5.0) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def active_id() -> str | None:
    snapshot = api("GET", "/v1/state")
    active = snapshot.get("active")
    return active["id"] if active else None


def clear() -> None:
    rid = active_id()
    if rid:
        api("POST", f"/v1/requests/{rid}/revoke", {})
        time.sleep(0.8)


def ask(reason: str) -> dict:
    return api(
        "POST",
        "/v1/requests",
        {
            "requester": "dsh",
            "reason": reason,
            "scopes": ["mouse", "keyboard"],
            "eta_seconds": 120,
        },
    )


def decide(action: str, rid: str | None = None) -> dict:
    return api("POST", "/v1/debug/decision", {"action": action, "request_id": rid})


def shot(name: str) -> None:
    image = ImageGrab.grab(all_screens=True)
    path = SHOT_DIR / name
    image.save(path)
    print("shot", path, image.size)


def main() -> None:
    clear()

    req = ask("帮我整理一下下载文件夹（演示）")
    print("request", req["id"])
    time.sleep(0.9)
    shot("dev_request.png")

    decide("defer", req["id"])
    time.sleep(0.9)
    shot("dev_waiting.png")

    decide("accept", req["id"])
    time.sleep(4.0)
    shot("dev_occupied.png")

    decide("pause", req["id"])
    time.sleep(0.9)
    shot("dev_paused.png")

    decide("resume", req["id"])
    time.sleep(1.0)
    shot("dev_resumed.png")

    decide("revoke", req["id"])
    time.sleep(1.6)
    shot("dev_revoked.png")

    req2 = ask("演示：这次我会拒绝")
    print("request", req2["id"])
    time.sleep(0.9)
    decide("deny", req2["id"])
    time.sleep(0.9)
    shot("dev_denied.png")
    print("done")


if __name__ == "__main__":
    main()
