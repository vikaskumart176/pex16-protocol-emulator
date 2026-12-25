#!/usr/bin/env python3
# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Run spi_master on the golden model and decode its pins as an SPI slave would.

This is the check that exercises side-set: SCK is produced entirely as a
side-effect of the OUT/IN/JMP instructions, so if side-set were to overwrite an
instruction's own pin write (or vice versa) the decoded byte would be wrong.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pexmodel import Pex16, load_hex  # noqa: E402

MOSI, SCK, MISO, CS_N = 0, 1, 2, 3
CFG = 0x0A9     # pinsel=1, side_en=1, side_tgt=0, shift_dir=1, in_base=2


def run(tx_bytes, miso_bits, max_cycles=4000):
    hexf = pathlib.Path(__file__).parent.parent / "build/spi_master.hex"
    m = Pex16(load_hex(hexf))
    m.cfg = CFG
    for b in tx_bytes:
        m.txf.push(b)
    m.run()

    samples = []            # (cs_n, sck, mosi) as a slave would see them
    miso_idx = 0
    prev_sck = 0
    for _ in range(max_cycles):
        # Drive MISO from the pattern, advancing on each SCK rising edge.
        bit = miso_bits[miso_idx % len(miso_bits)]
        m.pin_in = (bit << MISO)
        m.step()
        out, oe = m.drive()
        drv = lambda p: (out >> p) & 1 if (oe >> p) & 1 else 1
        sck = drv(SCK)
        samples.append((drv(CS_N), sck, drv(MOSI)))
        if sck and not prev_sck:
            miso_idx += 1
        prev_sck = sck
    return m, samples


def decode(samples):
    """Recover bytes the way an SPI slave does: sample MOSI on each SCK rise,
    MSB first, framed by CS_N low."""
    out, cur, n, prev_sck = [], 0, 0, 0
    for cs_n, sck, mosi in samples:
        if cs_n:
            cur, n, prev_sck = 0, 0, sck
            continue
        if sck and not prev_sck:
            cur = (cur << 1) | mosi
            n += 1
            if n == 8:
                out.append(cur)
                cur, n = 0, 0
        prev_sck = sck
    return out


def main():
    failures = 0

    for payload in ([0xA5], [0x00], [0xFF], [0x5A, 0x3C]):
        m, samples = run(payload, [0])
        got = decode(samples)[: len(payload)]
        ok = got == payload
        sent_s = str([hex(b) for b in payload])
        got_s = str([hex(b) for b in got])
        print(f"MOSI  sent={sent_s:<22} decoded={got_s:<22} "
              f"{'PASS' if ok else 'FAIL'}")
        failures += 0 if ok else 1

    # SCK must be low whenever CS_N is high, or a slave sees phantom clocks.
    m, samples = run([0xA5], [0])
    idle_bad = [i for i, (cs, sck, _) in enumerate(samples) if cs and sck]
    print(f"SCK idle-low while deselected: "
          f"{'PASS' if not idle_bad else f'FAIL at {idle_bad[:5]}'}")
    failures += 0 if not idle_bad else 1

    # Full duplex: a constant 1 on MISO must come back as 0xFF in the RX FIFO.
    m, _ = run([0x00], [1])
    rx = list(m.rxf.q)
    ok = rx and (rx[0] & 0xFF) == 0xFF
    rx_s = str([hex(v) for v in rx[:1]])
    print(f"MISO  all-ones -> RX FIFO {rx_s:<22} {'PASS' if ok else 'FAIL'}")
    failures += 0 if ok else 1

    print(f"\n{'ALL CHECKS PASSED' if failures == 0 else f'{failures} CHECK(S) FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
