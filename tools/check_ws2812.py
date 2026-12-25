#!/usr/bin/env python3
# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Run ws2812 on the golden model and read the pulses the way an LED does."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pexmodel import Pex16, load_hex  # noqa: E402

HEX = pathlib.Path(__file__).resolve().parent.parent / "build/ws2812.hex"
PERIOD = 19
NS = 1000 / 60      # one clock at 60 MHz

# ns. The high times satisfy both the 2016 and the V5 datasheets. The low times
# are V5 only: the old limit for a 1 (300-600) barely overlaps it.
T0H, T1H = (250, 380), (650, 950)
T0L, T1L = (580, 1000), (580, 1000)
RESET = 280_000


def pack(leds):
    """(r, g, b) tuples to FIFO words, zero padded to a whole word."""
    raw = [v for r, g, b in leds for v in (g, r, b)]
    raw += [0] * (len(raw) % 2)
    return [raw[i] << 8 | raw[i + 1] for i in range(0, len(raw), 2)]


def run(words, cycles):
    m = Pex16(load_hex(HEX))
    m.period = PERIOD
    m.run()
    words, trace = list(words), []
    for _ in range(cycles):
        if words and not m.txf.full:
            m.txf.push(words.pop(0))
        m.step()
        out, oe = m.drive()
        trace.append(out & oe & 1)
    return m, trace


def pulses(trace):
    """(high_ns, low_ns) for every pulse."""
    out, i = [], trace.index(1)
    while i < len(trace):
        hi = i
        while i < len(trace) and trace[i]:
            i += 1
        lo = i
        while i < len(trace) and not trace[i]:
            i += 1
        out.append((round((lo - hi) * NS), round((i - lo) * NS)))
    return out


def main():
    leds = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (0x12, 0xA5, 0x7E)]
    m, trace = run(pack(leds), 24 * len(leds) * 80 + 18000)
    seen = pulses(trace)
    bad = 0

    def report(name, ok, detail=""):
        nonlocal bad
        bad += not ok
        print(f"{name:<28} {'PASS' if ok else 'FAIL'}  {detail}")

    bits = [int(h > 500) for h, _ in seen]
    raw = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    got = [(raw[i + 1], raw[i], raw[i + 2]) for i in range(0, len(raw) - 2, 3)]
    report("colours", got == leds and len(bits) == 24 * len(leds), got)

    # the last low is the reset gap, so it has its own limit
    for name, bit, side, (lo, hi) in (("0 high time", 0, 0, T0H), ("1 high time", 1, 0, T1H),
                                      ("0 low time", 0, 1, T0L), ("1 low time", 1, 1, T1L)):
        t = [p[side] for p, b in zip(seen[:-1], bits) if b == bit]
        report(name, lo <= min(t) and max(t) <= hi,
               f"{min(t)}-{max(t)} ns, limit {lo}-{hi}")
    report("idles low to latch", seen[-1][1] > RESET, f"{seen[-1][1] / 1000:.0f} us")
    report("no overrun", not m.ovr)

    print("\nALL CHECKS PASSED" if not bad else f"\n{bad} CHECK(S) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
