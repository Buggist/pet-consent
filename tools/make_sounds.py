#!/usr/bin/env python3
"""Generate the small UI sounds as 16-bit mono WAV files."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "sounds"
RATE = 44100


def tone(freq: float, duration: float, volume: float = 0.32) -> list[int]:
    count = int(RATE * duration)
    samples: list[int] = []
    fade_in = max(1, int(0.012 * RATE))
    fade_out = max(1, int(0.040 * RATE))
    for i in range(count):
        env = min(1.0, i / fade_in, (count - i) / fade_out)
        value = math.sin(2 * math.pi * freq * i / RATE)
        # A little second harmonic makes it feel like a UI chime.
        value = value * 0.82 + math.sin(4 * math.pi * freq * i / RATE) * 0.18
        samples.append(int(32767 * volume * env * value))
    return samples


def silence(duration: float) -> list[int]:
    return [0] * int(RATE * duration)


def write(name: str, samples: list[int]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{name}.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(b"".join(struct.pack("<h", max(-32768, min(32767, s))) for s in samples))
    print(f"wrote {path}")


def main() -> None:
    write("request", tone(880, 0.10, 0.28) + silence(0.03) + tone(1174, 0.14, 0.26))
    write("grant", tone(660, 0.09, 0.24) + silence(0.02) + tone(880, 0.13, 0.26))
    write("deny", tone(392, 0.10, 0.24) + silence(0.02) + tone(294, 0.16, 0.22))
    write("revoke", tone(440, 0.09, 0.24) + silence(0.02) + tone(330, 0.18, 0.22))
    write("done", tone(784, 0.07, 0.22) + silence(0.01) + tone(1046, 0.07, 0.22) + silence(0.01) + tone(1318, 0.14, 0.20))
    # Soft bell for the unified "notice" call: friendly, not a demand.
    write("notice", tone(988, 0.08, 0.20) + silence(0.02) + tone(1319, 0.20, 0.18))


if __name__ == "__main__":
    main()
