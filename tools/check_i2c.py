#!/usr/bin/env python3
# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Run i2c_master on the golden model against a simple I2C slave."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pexmodel import Pex16, load_hex  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
SDA, SCL = 1, 2
CFG = 0x039     # pinsel=1, side_en=1, side_tgt=1, shift_dir=1, in_base=0
PERIOD = 20


class Slave:
    """Watches the bus, records what it sees, pulls SDA low to ACK."""

    def __init__(self, ack=True):
        self.ack = ack
        self.pull = False
        self.events = []
        self.prev = SDA | SCL
        self.active = False
        self.n = self.cur = 0

    def level(self, low):
        bus = (SDA | SCL) & ~low
        return bus & ~SDA if self.pull else bus

    def step(self, bus):
        rose, fell = bus & ~self.prev, self.prev & ~bus
        if bus & self.prev & SCL:
            if fell & SDA:
                self.events.append("START")
                self.active, self.n, self.cur = True, 0, 0
            elif rose & SDA:
                self.events.append("STOP")
                self.active = False
        elif self.active and rose & SCL:
            self.n += 1
            if self.n <= 8:
                self.cur = (self.cur << 1) | (bus & SDA)
            else:
                self.events.append(self.cur)
        elif self.active and fell & SCL:
            if self.n == 8:
                self.pull = self.ack
            elif self.n == 9:
                self.pull = False
                self.n = self.cur = 0
        self.prev = bus


def run(hexf, data, ack=True, gap=0, cycles=3000):
    """gap = cycles the host waits before queueing each byte."""
    m = Pex16(load_hex(hexf))
    m.cfg, m.period = CFG, PERIOD
    m.run()
    slave, trace, hard_high = Slave(ack), [], False
    for cyc in range(cycles):
        if data and cyc % max(gap, 1) == 0:
            m.txf.push(data[0] << 8)
            data = data[1:]
        out, oe = m.drive()
        m.pin_in = slave.level(oe & ~out)
        m.step()
        out, oe = m.drive()
        hard_high |= bool(out & oe & (SDA | SCL))
        slave.step(slave.level(oe & ~out))
        trace.append(slave.level(oe & ~out))
    return m, slave.events, trace, hard_high


def scl_widths(trace):
    """Lengths of the complete SCL high and low phases."""
    widths, level, n = {0: [], 1: []}, None, 0
    for bus in trace:
        scl = int(bool(bus & SCL))
        if scl != level:
            if level is not None:
                widths[level].append(n)
            level, n = scl, 0
        n += 1
    return widths[1][1:], widths[0]     # first high phase is bus idle


def main():
    hexf = sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/i2c_master.hex"
    bad = 0

    def report(name, ok, detail=""):
        nonlocal bad
        bad += not ok
        print(f"{name:<34} {'PASS' if ok else 'FAIL ' + str(detail)}")

    for data, ack, gap in (([0x50, 0xA5], True, 0), ([0x00, 0xFF], True, 0),
                           ([0x7E, 0x01], False, 0), ([0x50, 0xA5], True, 700),
                           ([0x50, 0xA5, 0x3C, 0xC3], True, 0)):
        m, events, trace, hard = run(hexf, list(data), ack, gap)
        want = []
        for i in range(0, len(data), 2):
            want += ["START", *data[i:i + 2], "STOP"]
        name = " ".join(f"{b:02X}" for b in data)
        name += ("" if ack else " no slave") + (" slow host" if gap else "")
        report(f"{name}: bytes", events == want, events)
        rx = [0 if ack else 3] * (len(data) // 2)
        report(f"{name}: ACKs read by master", list(m.rxf.q) == rx, list(m.rxf.q))
        high, low = scl_widths(trace)
        worst = min(high + low, default=0)
        report(f"{name}: SCL min phase", worst >= PERIOD - 2, f"{worst} cycles")
        report(f"{name}: bus released after", trace[-1] == SDA | SCL)
        report(f"{name}: open-drain, no overrun", not hard and not m.ovr)

    print("\nALL CHECKS PASSED" if not bad else f"\n{bad} CHECK(S) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
