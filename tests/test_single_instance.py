"""Only one pet per session, and the API must not share its port.

Regression 2026-11-23: launching the pet twice produced two live pets that both
bound 127.0.0.1:38471 (Windows SO_REUSEADDR lets a second bind succeed), so
`petctl` talked to whichever one accepted the connection, and the user saw two
pets fighting for the same hotkeys.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import uuid

import pytest

from app import win32
from app.config import ROOT
from app.protocol import _port_in_use


def test_the_mutex_slot_is_exclusive_across_processes() -> None:
    name = "DSHPetSelftest" + uuid.uuid4().hex[:8]
    assert win32.acquire_single_instance(name) is True  # this process holds it

    code = (
        "import sys; "
        f"sys.path.insert(0, {str(ROOT)!r}); "
        f"from app import win32; print(int(win32.acquire_single_instance({name!r})))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "0", "a second process must not get the slot"


def test_a_port_with_a_listener_reads_as_taken() -> None:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        assert _port_in_use("127.0.0.1", port) is True
    finally:
        listener.close()


def test_a_free_port_reads_as_free() -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    assert _port_in_use("127.0.0.1", port) is False


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Win32 only")
