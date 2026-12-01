"""Batch files must stay ASCII, or cmd.exe mis-parses them.

Regression: 启动桌宠.bat was written as UTF-8 containing Chinese comments. cmd.exe
read those bytes as the OEM code page, the ``rem`` lines merged with following
commands and the console printed nonsense like ``'ick' 不是内部或外部命令`` and
``can't open file '...(that'``. LF line endings are fine (petctl.bat has always
used them); non-ASCII bytes are not.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_bat_files_are_ascii_only():
    batches = sorted(ROOT.glob("*.bat"))
    assert batches, "expected at least one .bat launcher"
    for bat in batches:
        data = bat.read_bytes()
        offenders = [i for i, byte in enumerate(data) if byte >= 128]
        assert not offenders, f"{bat.name} has non-ASCII bytes at offsets {offenders[:5]}"
