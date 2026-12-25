#!/usr/bin/env python3
# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Run spi_master on the golden model against a mode 0 slave, both directions."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pexmodel import Pex16, load_hex  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
MOSI, SCK, MISO, CS_N = 0, 1, 2, 3
CFG = 0x0A9     # pinsel=1, side_en=1, side_tgt=0, shift_dir=1, in_base=2


def run(hexf, send, reply, lag=0, cycles=1500):
    """lag = extra clocks before the slave's MISO change reaches the chip."""
    m = Pex16(load_hex(hexf))
    m.cfg = CFG
    m.run()
    send, reply = list(send), list(reply)
    miso = [0] * (lag + 1)
    slave_got, master_got = [], []
    old_cs, old_sck = 1, 0
    out_sr = in_sr = n = selects = 0
    clock_ok = True

    for _ in range(cycles):
        if send and not m.txf.full:
            m.txf.push(send.pop(0))
        out, oe = m.drive()
        cs = (out >> CS_N) & 1 if (oe >> CS_N) & 1 else 1
        sck = (out >> SCK) & 1 if (oe >> SCK) & 1 else 0
        if old_cs and not cs:
            selects += 1
            out_sr = reply.pop(0) if reply else 0
            in_sr = n = 0
        if cs and sck:
            clock_ok = False
        if not cs and sck and not old_sck:
            in_sr = (in_sr << 1) | ((out >> MOSI) & 1)
            n += 1
            if n == 8:
                slave_got.append(in_sr)
        if not cs and old_sck and not sck:
            out_sr = (out_sr << 1) & 0xFF
        old_cs, old_sck = cs, sck

        miso = miso[1:] + [out_sr >> 7]
        m.pin_in = miso[0] << MISO
        m.step()
        while not m.rxf.empty:
            master_got.append(m.rxf.pop())
    return slave_got, master_got, selects, clock_ok


def main():
    hexf = sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/spi_master.hex"
    send = [0xA5, 0x00, 0xFF, 0x5A, 0x3C]
    reply = [0x96, 0xFF, 0x01, 0x80, 0xA5]
    bad = 0

    def report(name, got, want):
        nonlocal bad
        bad += got != want
        print(f"{name:<30} {'PASS' if got == want else f'FAIL got {got}, want {want}'}")

    for lag in (0, 1):
        slave_got, master_got, selects, clock_ok = run(hexf, send, reply, lag)
        report(f"MOSI, slave lag {lag}", slave_got, send)
        report(f"MISO, slave lag {lag}", master_got, reply)
        report(f"one CS_N pulse per byte, lag {lag}", selects, len(send))
        report(f"SCK low while idle, lag {lag}", clock_ok, True)

    print("\nALL CHECKS PASSED" if not bad else f"\n{bad} CHECK(S) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
