#!/usr/bin/env python3
# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Run uart_tx on the golden model and decode its TX pin as a UART receiver would.

This is the first end-to-end proof that the ISA can express a real protocol:
it samples the modelled pin at the mid-bit points an independent receiver would
choose, and checks both the recovered byte and the exactness of every bit edge.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pexmodel import Pex16, load_hex  # noqa: E402


def run(period, payload, max_cycles=200000):
    m = Pex16(load_hex(pathlib.Path(__file__).parent.parent / "build/uart_tx.hex"))
    m.period = period
    for b in payload:
        m.txf.push(b)
    m.run()

    trace = []          # (t, tx level) sampled every cycle
    edges = []          # cycles at which TX changed
    prev = None
    for _ in range(max_cycles):
        m.step()
        tx = m.drive()[0] & 1
        trace.append((m.cycle, tx))
        if prev is not None and tx != prev:
            edges.append(m.cycle)
        prev = tx
    return m, trace, edges


def decode(trace, period, start_search_from=0):
    """Decode 8N1 the way a real receiver does: find the falling edge of the
    start bit, sample half a period in, then every period after that."""
    lvl = {c: v for c, v in trace}
    cycles = [c for c, _ in trace]
    out = []
    i = start_search_from
    end = len(cycles) - 1
    while i < end:
        c = cycles[i]
        if lvl[c] == 1 and i + 1 < end and lvl[cycles[i + 1]] == 0:
            start = cycles[i + 1]
            mid = start + period // 2
            if mid + 9 * period > cycles[-1]:
                break
            if lvl.get(mid, 1) != 0:
                i += 1
                continue
            byte = 0
            for b in range(8):
                s = mid + (b + 1) * period
                byte |= lvl.get(s, 1) << b
            stop = lvl.get(mid + 9 * period, 0)
            out.append((byte, stop, start))
            i = cycles.index(mid + 9 * period)
        i += 1
    return out


def main():
    failures = 0
    for period, payload in [(16, [0x41]), (16, [0x55, 0xAA, 0x00, 0xFF]),
                            (521, [0x4B])]:
        m, trace, edges = run(period, payload)
        got = decode(trace, period)
        bytes_got = [g[0] for g in got][: len(payload)]
        stops = [g[1] for g in got][: len(payload)]

        ok = bytes_got == payload and all(stops)
        print(f"\nPERIOD={period:4d}  sent={[hex(b) for b in payload]}")
        print(f"  decoded = {[hex(b) for b in bytes_got]}  stop bits = {stops}")

        # every data edge must sit at a constant offset from its deadline
        if len(got) >= 1:
            frame_start = got[0][2]
            offs = [(e - frame_start) % period for e in edges
                    if e >= frame_start and e < frame_start + 10 * period]
            consistent = len(set(offs)) <= 1
            print(f"  edge offsets within the frame: {sorted(set(offs))} "
                  f"-> {'CONSTANT' if consistent else 'JITTERING'}")
            ok = ok and consistent

        print(f"  ovr={m.ovr} err={m.err}  -> {'PASS' if ok else 'FAIL'}")
        failures += 0 if ok else 1

    # a deliberately short period must report overrun rather than skew silently
    m, _, _ = run(2, [0x41], max_cycles=400)
    print(f"\nPERIOD=2 (body cannot fit): ovr={m.ovr} "
          f"-> {'PASS (reported)' if m.ovr else 'FAIL (silent skew)'}")
    failures += 0 if m.ovr else 1

    print(f"\n{'ALL CHECKS PASSED' if failures == 0 else f'{failures} CHECK(S) FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
