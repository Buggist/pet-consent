"""Dev-only: end-to-end check of ``petctl watch`` / ``check`` against a real API.

    .venv\\Scripts\\python.exe tools\\watch_selftest.py

Starts a throwaway local API (own port, temp data dir) so it never touches the
pet you are actually running, then drives the real CLI functions:

1. ask  -> granted
2. watch in a thread  -> must return within a few hundred ms of the revoke
3. check -> 0 while granted, 12 after the revoke
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DATA = Path(tempfile.mkdtemp(prefix="petwatch-"))
os.environ["DSHPET_DATA_DIR"] = str(DATA)

from app import cli  # noqa: E402  (must import after DSHPET_DATA_DIR is set)
from app.protocol import ApiServer  # noqa: E402
from app.state_machine import StateMachine  # noqa: E402

CFG = {
    "port": 39900,
    "timeout_seconds": 20,
    "grace_seconds": 0,
    "lease_seconds": 0,
    "max_lease_seconds": 0,
}

TOKEN = uuid.uuid4().hex


def main() -> int:
    machine = StateMachine(dict(CFG))
    server = ApiServer(machine, dict(CFG), TOKEN)
    port = server.start()
    (DATA / "token").write_text(TOKEN, encoding="utf-8")
    (DATA / "runtime.json").write_text(
        json.dumps({"port": port, "pid": os.getpid()}), encoding="utf-8"
    )
    print(f"temp API on port {port}, data {DATA}")

    ok = True
    req = machine.request("dsh", "自检：假任务", ["mouse"])
    machine.accept(req.id, "selftest")
    print("check (granted) ->", cli.main(["check"]))
    print("status         ->", req.id)

    result: dict[str, object] = {}
    watch_started = time.monotonic()

    def watch() -> None:
        started = time.monotonic()
        code = cli.main(["watch", "--poll", "30"])
        result["code"] = code
        result["elapsed"] = time.monotonic() - started

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    time.sleep(1.0)  # let the long poll actually block
    revoke_at = time.monotonic()
    machine.revoke(req.id, "selftest")
    thread.join(timeout=10)

    code = result.get("code")
    elapsed = float(result.get("elapsed") or 0.0)
    lag = (watch_started + elapsed) - revoke_at
    print(f"watch returned {code} {lag * 1000:.0f} ms after the revoke")
    if code != cli.EXIT_REVOKED:
        print("FAIL: watch should exit 12")
        ok = False
    if lag > 1.0:
        print("FAIL: revoke took more than a second to reach watch")
        ok = False
    print("check (revoked) ->", cli.main(["check"]))

    server.stop()
    print("PASS" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        # Never leave a fake token/runtime.json behind: petctl would pick it up.
        shutil.rmtree(DATA, ignore_errors=True)
