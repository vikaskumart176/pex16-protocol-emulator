#!/usr/bin/env python3
# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Send UART frames into uart_rx on the golden model and check what it receives."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pexmodel import Pex16, load_hex  # noqa: E402

HEX = pathlib.Path(__file__).resolve().parent.parent / "build/uart_rx.hex"
CFG = 0x041     # pinsel=1, shift_dir=0, in_base=1
RX = 1


def frame(byte, stop=1):
    return [0] + [(byte >> i) & 1 for i in range(8)] + [stop]


def line(bits, bit_len, idle=40):
    """Line level for every clock. bit_len may be fractional."""
    n = round(len(bits) * bit_len)
    return ([1] * idle + [bits[min(int(i / bit_len), len(bits) - 1)] for i in range(n)]
            + [1] * int(3 * bit_len))


def run(levels, half):
    m = Pex16(load_hex(HEX))
    m.cfg, m.period, m.pin_in = CFG, half, 1 << RX
    m.sync2 = [1 << RX, 1 << RX]
    m.run()
    got = []
    for lvl in levels:
        m.pin_in = lvl << RX
        m.step()
        while not m.rxf.empty:
            got.append(m.rxf.pop())
    return m, got


def main():
    bad = 0

    def report(name, got, want, ok=True):
        nonlocal bad
        ok = ok and got == want
        bad += not ok
        print(f"{name:<32} {'PASS' if ok else f'FAIL got {got}, want {want}'}")

    data = [0x41, 0x00, 0xFF, 0x55, 0xAA, 0x80, 0x01]
    bits = sum((frame(b) for b in data), [])
    for name, half, scale in (("back to back", 16, 1), ("115200 baud", 260, 521 / 520),
                              ("sender 3% slow", 100, 1.03), ("sender 3% fast", 100, 0.97)):
        m, got = run(line(bits, 2 * half * scale), half)
        report(name, got, data, not m.ovr and m.status == 0)

    glitch = [1] * 40 + [0] * 10 + [1] * 200
    m, got = run(glitch + line(frame(0x41), 200), 100)
    report("short glitch ignored", got, [0x41])

    m, got = run(line(frame(0x41, stop=0) + [0] * 5 + [1] * 2 + frame(0x42), 200), 100)
    report("bad stop bit dropped", got, [0x42], m.status == 1)

    print("\nALL CHECKS PASSED" if not bad else f"\n{bad} CHECK(S) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
