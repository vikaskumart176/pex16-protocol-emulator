#!/usr/bin/env python3
# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Run irig_b on the golden model, decode the time and measure the edges."""
import datetime
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pexmodel import Pex16, load_hex  # noqa: E402

HEX = pathlib.Path(__file__).resolve().parent.parent / "build/irig_b.hex"
CFG = 0x021     # pinsel=1, shift_dir=1
PPS = 1


def encode(when):
    """The 20 FIFO words for one second."""
    bits = [0] * 100

    def put(pos, value, n):
        for i in range(n):
            bits[pos + i] = (value >> i) & 1

    day = when.timetuple().tm_yday
    sbs = when.hour * 3600 + when.minute * 60 + when.second
    for pos, value, tens in ((1, when.second, 3), (10, when.minute, 3), (20, when.hour, 2),
                             (30, day % 100, 4), (50, when.year % 100, 4)):
        put(pos, value % 10, 4)
        put(pos + 5, value // 10, tens)
    put(40, day // 100, 2)
    put(80, sbs, 9)
    put(90, sbs >> 9, 8)

    sym = [0b10 if b else 0b00 for b in bits]
    for pos in [0, *range(9, 100, 10)]:
        sym[pos] = 0b11
    words = []
    for i in range(0, 100, 5):
        w = 0
        for s in sym[i:i + 5]:
            w = w << 2 | s
        words.append(w << 6)
    return words


def run(words, period, cycles, pps_at=50):
    m = Pex16(load_hex(HEX))
    m.cfg, m.period = CFG, period
    m.run()
    words, edges, last = list(words), [], 0
    for cyc in range(cycles):
        if words and not m.txf.full:
            m.txf.push(words.pop(0))
        m.pin_in = int(cyc >= pps_at) << PPS
        m.step()
        level = m.pins & m.dirs & 1
        if level != last:
            edges.append(cyc)
            last = level
    return m, edges


def decode(edges, period):
    """(datetime, straight binary seconds) for each whole frame."""
    widths = [(b - a) / (2 * period) for a, b in zip(edges[0::2], edges[1::2])]
    sym = "".join("0" if w < 3.5 else "1" if w < 6.5 else "M" for w in widths)
    frames = []
    for f in range(0, len(sym) - 99, 100):
        s = sym[f:f + 100]
        if [i for i, c in enumerate(s) if c == "M"] != [0, *range(9, 100, 10)]:
            return "markers in the wrong place"

        def field(*parts):
            return sum(scale << i for pos, n, scale in parts
                       for i in range(n) if s[pos + i] == "1")

        day = field((30, 4, 1), (35, 4, 10), (40, 2, 100))
        when = datetime.datetime(2000 + field((50, 4, 1), (55, 4, 10)), 1, 1,
                                 field((20, 4, 1), (25, 2, 10)),
                                 field((10, 4, 1), (15, 3, 10)),
                                 field((1, 4, 1), (6, 3, 10)))
        frames.append((when + datetime.timedelta(days=day - 1),
                       field((80, 9, 1), (90, 8, 512))))
    return frames


def main():
    bad = 0

    def report(name, ok, detail=""):
        nonlocal bad
        bad += not ok
        print(f"{name:<28} {'PASS' if ok else 'FAIL'}  {detail}")

    # rolls over into a new year, so every field changes
    start = datetime.datetime(2028, 12, 31, 23, 59, 59)
    times = [start, start + datetime.timedelta(seconds=1)]
    period = 40         # shortened so two whole frames stay quick
    m, edges = run(sum((encode(t) for t in times), []), period, 2 * 2000 * period + 500)
    want = [(t, t.hour * 3600 + t.minute * 60 + t.second) for t in times]
    got = decode(edges, period)
    report("two frames decode", got == want and not m.ovr,
           " / ".join(str(t) for t, _ in got) if isinstance(got, list) else got)
    rises = edges[0::2]
    report("frame is exactly 1 s", rises[100] - rises[0] == 2000 * period,
           f"{rises[100] - rises[0]} of {2000 * period} clocks")

    # real rate, first three bits: marker, 1, 0
    ms = 60_000
    m, edges = run([0b1110_0000_0000_0000], 30_000, 26 * ms)
    report("starts on the PPS edge", edges[0] - 50 <= 10, f"{edges[0] - 50} clocks after")
    highs = [(b - a) / ms for a, b in zip(edges[0::2], edges[1::2])][:3]
    ok = all(abs(h - w) < 0.001 for h, w in zip(highs, (8, 5, 2)))
    report("8 / 5 / 2 ms pulses", ok, " / ".join(f"{h:.4f}" for h in highs))

    print("\nALL CHECKS PASSED" if not bad else f"\n{bad} CHECK(S) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
