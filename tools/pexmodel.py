#!/usr/bin/env python3
# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Cycle-accurate golden model of the PEX-16 engine.

The RTL is checked against this model cycle by cycle, so a mismatch is reported
at the cycle it happens rather than ten thousand cycles later at a wrong pin.
Written before the RTL on purpose: it forces every timing rule to be executable
rather than prose.

Timing contract implemented here (and required of the RTL):
  1. Every instruction retires in exactly 1 cycle, plus DLY idle cycles.
  2. DLY idles *after* the effect -- outputs hold their NEW value through it.
  3. During any stall T keeps counting, outputs hold, inputs keep being sampled.
  4. The instruction after WAITT executes the cycle AFTER the deadline is hit,
     so every edge sits at a constant +1 cycle from its deadline.
  5. WAITT does DEADLINE += PERIOD (never T + PERIOD), so jitter cannot
     accumulate across branch paths.
  6. If T has already passed DEADLINE, WAITT falls through and sets OVR.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import isa_tables as T  # noqa: E402

MASK16 = 0xFFFF
MASK8 = 0xFF
DEPTH = T.META["imem_depth"]

_OP = {v: k for k, v in T.OPCODES.items()}
_COND = {v: k for k, v in T.JMP_COND.items()}
_ALU = {v: k for k, v in T.ALU_FUNC.items()}
_SYS = {v: k for k, v in T.SYS_SUBOP.items()}
_REG = {v: k for k, v in T.MOVREG.items()}
_DEST = {v: k for k, v in T.DEST2.items()}


def bitrev16(v):
    return int(f"{v & MASK16:016b}"[::-1], 2)


class Fifo:
    def __init__(self, depth=4):
        self.depth = depth
        self.q = []

    @property
    def empty(self):
        return not self.q

    @property
    def full(self):
        return len(self.q) >= self.depth

    def push(self, v):
        if self.full:
            return False
        self.q.append(v & MASK16)
        return True

    def pop(self):
        return self.q.pop(0) if self.q else None


class Pex16:
    def __init__(self, imem=None, pin_in=0):
        self.imem = list(imem or [])
        self.imem += [0] * (DEPTH - len(self.imem))
        self.reset()
        self.pin_in = pin_in & 0xFFF   # 12 capture-capable pins

    def reset(self):
        self.pc = 0
        self.x = self.y = 0
        self.osr = self.isr = 0
        self.osr_cnt = self.isr_cnt = 0
        self.t = 0
        self.deadline = 0
        self.period = 0
        self.pins = 0
        self.dirs = 0           # reset = all inputs = all high-Z
        self.cfg = 0
        self.zf = self.cf = False
        self.ovr = False
        self.halted = True
        self.err = 0
        self.status = 0
        self.txf = Fifo()
        self.rxf = Fifo()
        self.dly_left = 0
        self.cycle = 0
        self.retired = 0
        self.sync2 = [0, 0]
        self.seen = 0

    # --- CFG accessors -------------------------------------------------
    def _cfg(self, name):
        r = T.CFG_BITS[name]
        w = r["hi"] - r["lo"] + 1
        return (self.cfg >> r["lo"]) & ((1 << w) - 1)

    @property
    def pinsel(self):
        return self._cfg("pinsel")

    @property
    def side_en(self):
        return self._cfg("side_en")

    @property
    def side_tgt(self):
        return self._cfg("side_tgt")

    @property
    def shift_dir(self):
        return self._cfg("shift_dir")

    @property
    def in_base(self):
        return self._cfg("in_base")

    # --- external pin view ---------------------------------------------
    def drive(self):
        """What the pads see: (uio_out, uio_oe)."""
        return self.pins & MASK8, self.dirs & MASK8

    def pin_state(self):
        """Value read back on each protocol pin: driven value if we drive it,
        otherwise the externally applied level."""
        out, oe = self.drive()
        return ((out & oe) | (self.pin_in & ~oe)) & MASK8

    def _sample(self):
        """2-flop synchroniser on the input-capable pins."""
        self.seen = self.sync2[1]       # what logic sees before this clock edge
        self.sync2[1] = self.sync2[0]
        self.sync2[0] = self.pin_state() | (self.pin_in & 0xF00)

    @property
    def pin_sync(self):
        return self.seen

    def run(self, start_pc=0):
        self.pc = start_pc
        self.halted = False
        self.ovr = False

    def load(self, words, base=0):
        if not self.halted:
            self.err |= 1          # ERR_BUSY: writes are refused while running
            return False
        for i, w in enumerate(words):
            self.imem[base + i] = w & MASK16
        return True

    # --- decode helpers -------------------------------------------------
    @staticmethod
    def decode(w):
        op = (w >> 13) & 0x7
        operand = w & 0x3FF
        return op, operand

    def _dly_side(self, w):
        if self.side_en:
            return (w >> 11) & 0x3, (w >> 10) & 0x1
        return (w >> 10) & 0x7, None

    def _read_reg(self, sel):
        return {
            0: self.pins, 1: self.dirs, 2: self.x, 3: self.y,
            4: self.osr, 5: self.isr, 6: self.t, 7: 0,
        }[sel] & MASK16

    def _write_reg(self, sel, val):
        val &= MASK16
        if sel == 0:
            self.pins = val & MASK8
        elif sel == 1:
            self.dirs = val & MASK8
        elif sel == 2:
            self.x = val
        elif sel == 3:
            self.y = val
        elif sel == 4:
            self.osr = val
        elif sel == 5:
            self.isr = val
        # 6 (T) and 7 (ZERO) are read-only / discard

    def _apply_side(self, side):
        if side is None:
            return
        bit = 1 << self.pinsel
        if self.side_tgt:
            self.dirs = (self.dirs | bit) if side else (self.dirs & ~bit)
        else:
            self.pins = (self.pins | bit) if side else (self.pins & ~bit)

    def step(self):
        """Advance exactly one clock. Returns a short trace string."""
        self.cycle += 1
        self._sample()
        if self.halted:
            return "halted"
        self.t = (self.t + 1) & MASK16

        if self.dly_left:
            self.dly_left -= 1
            return "dly"

        w = self.imem[self.pc]
        op, operand = self.decode(w)
        dly, side = self._dly_side(w)
        name = _OP[op]
        next_pc = (self.pc + 1) % DEPTH
        note = name

        if name == "SET":
            self._write_reg(_sel_dest((operand >> 8) & 0x3), operand & MASK8)

        elif name == "WAIT":
            mode = (operand >> 8) & 0x3
            if mode == T.WAIT_MODE["TIME"]:
                if self.period == 0:
                    self.err |= 2            # PERIOD=0 would spin forever
                elif _before(self.t, self.deadline):
                    return "waitt-stall"     # hold: do not retire, do not advance
                else:
                    if _before(self.deadline, self.t) and self.t != self.deadline:
                        self.ovr = True
                    self.deadline = (self.deadline + self.period) & MASK16
                note = "WAITT"
            else:
                pol = (operand >> 7) & 1
                pin = operand & 0x7
                if ((self.pin_sync >> pin) & 1) != pol:
                    return "waitpin-stall"
                note = f"WAIT PIN{pin}={pol}"

        elif name == "OUT":
            n = (operand & 0x1F) + 1
            dest = _sel_dest((operand >> 8) & 0x3)
            if self.shift_dir:
                bits = (self.osr >> (16 - n)) & ((1 << n) - 1)
                self.osr = (self.osr << n) & MASK16
            else:
                bits = self.osr & ((1 << n) - 1)
                self.osr >>= n
            self.osr_cnt = max(0, self.osr_cnt - n)
            if dest in (0, 1):
                mask = (1 << n) - 1
                cur = self.pins if dest == 0 else self.dirs
                self._write_reg(dest, (cur & ~mask) | (bits & mask))
            else:
                self._write_reg(dest, bits)
            note = f"OUT {_DEST[(operand >> 8) & 0x3]},{n}"

        elif name == "IN":
            n = (operand & 0x1F) + 1
            src = (operand >> 8) & 0x3
            val = (self.pin_sync >> self.in_base) if src == 0 \
                else self._read_reg(_sel_dest(src))
            bits = val & ((1 << n) - 1)
            if self.shift_dir:
                self.isr = ((self.isr << n) | bits) & MASK16
            else:
                self.isr = ((self.isr >> n) | (bits << (16 - n))) & MASK16
            self.isr_cnt = min(16, self.isr_cnt + n)
            note = f"IN {n}"

        elif name == "JMP":
            cond = (operand >> 7) & 0x7
            off = operand & 0x7F
            off = off - 128 if off & 0x40 else off
            taken = self._cond(cond)
            if taken:
                next_pc = (self.pc + 1 + off) % DEPTH
            note = f"JMP {_COND[cond]}{'  taken' if taken else ''}"

        elif name == "MOV":
            d = (operand >> 7) & 0x7
            s = (operand >> 4) & 0x7
            tr = (operand >> 2) & 0x3
            v = self._read_reg(s)
            if tr == T.TRANSFORM["inv"]:
                v = ~v & MASK16
            elif tr == T.TRANSFORM["rev"]:
                v = bitrev16(v)
            self._write_reg(d, v)
            note = f"MOV {_REG[d]},{_REG[s]}"

        elif name == "ALU":
            func = (operand >> 7) & 0x7
            dbit = (operand >> 6) & 1
            srcsel = (operand >> 5) & 1
            imm = operand & 0x1F
            a = self.y if dbit else self.x
            b = (self.y if imm & 1 else self.x) if srcsel else imm
            r, carry = _alu(_ALU[func], a, b)
            self.zf = (r & MASK16) == 0
            self.cf = carry
            if _ALU[func] != "CMP":
                if dbit:
                    self.y = r & MASK16
                else:
                    self.x = r & MASK16
            note = f"{_ALU[func]} {'Y' if dbit else 'X'}"

        elif name == "SYS":
            if operand & (1 << 9):
                next_pc = operand & 0x1FF
                note = f"JABS {next_pc:03x}"
            else:
                sub = (operand >> 6) & 0x7
                imm = operand & 0x3F
                sname = _SYS[sub]
                note = f"SYS {sname}"
                if sname == "PUSH":
                    if self.rxf.full:
                        return "push-stall"
                    self.rxf.push(self.isr)
                    self.isr = 0
                    self.isr_cnt = 0
                elif sname == "PULL":
                    if self.txf.empty:
                        return "pull-stall"
                    self.osr = self.txf.pop()
                    self.osr_cnt = 16
                elif sname == "SETPER":
                    self.period = self.x
                    if self.period == 0:
                        self.err |= 2
                elif sname == "SYNC":
                    self.deadline = (self.t + self.period) & MASK16
                    self.ovr = False
                elif sname == "SETCFG":
                    # SETCFG reaches only the low six bits; in_base is host-set.
                    self.cfg = (self.cfg & ~0x3F) | imm
                elif sname == "STATUS":
                    self.status = imm
                elif sname == "HALT":
                    self.halted = True
                    self.dirs = 0          # safe state: every protocol pin high-Z
                    self.retired += 1
                    return "SYS HALT"

        self._apply_side(side)
        self.pc = next_pc
        self.dly_left = dly
        self.retired += 1
        return note

    def _cond(self, c):
        n = _COND[c]
        if n == "always":
            return True
        if n == "xz":
            return self.x == 0
        if n == "yz":
            return self.y == 0
        if n == "xnz":
            if self.x != 0:
                self.x = (self.x - 1) & MASK16
                return True
            return False
        if n == "ynz":
            if self.y != 0:
                self.y = (self.y - 1) & MASK16
                return True
            return False
        if n == "pin":
            return bool((self.pin_sync >> self.pinsel) & 1)
        if n == "osrne":
            return self.osr_cnt > 0
        if n == "zf":
            return self.zf
        raise AssertionError(n)


def _sel_dest(d):
    return d  # dest2 codes coincide with the low movreg codes by construction


def _before(a, b):
    """Has counter a not yet reached b, in 16-bit wrap-around order?"""
    return ((b - a) & MASK16) != 0 and ((b - a) & MASK16) < 0x8000


def _alu(func, a, b):
    if func == "ADD":
        r = a + b
        return r & MASK16, r > MASK16
    if func in ("SUB", "CMP"):
        r = a - b
        return r & MASK16, r < 0
    if func == "AND":
        return a & b, False
    if func == "OR":
        return a | b, False
    if func == "XOR":
        return a ^ b, False
    if func == "SHL":
        return (a << (b & 15)) & MASK16, False
    if func == "SHR":
        return (a >> (b & 15)) & MASK16, False
    raise AssertionError(func)


def load_hex(path):
    words = []
    for line in pathlib.Path(path).read_text().split():
        words.append(int(line, 16))
    return words


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Run a PEX-16 program on the model")
    ap.add_argument("hexfile")
    ap.add_argument("-c", "--cycles", type=int, default=200)
    ap.add_argument("--tx", type=lambda s: int(s, 0), action="append", default=[],
                    help="push a word into the TX FIFO before running")
    ap.add_argument("--trace", action="store_true")
    a = ap.parse_args()

    m = Pex16(load_hex(a.hexfile))
    for v in a.tx:
        m.txf.push(v)
    m.run()
    for _ in range(a.cycles):
        pc = m.pc
        note = m.step()
        if a.trace:
            out, oe = m.drive()
            print(f"t={m.t:5d} pc={pc:03x} out={out:08b} oe={oe:08b} "
                  f"dl={m.deadline:5d} x={m.x:5d} {note}")
        if m.halted:
            break
    print(f"\nretired={m.retired} cycles={m.cycle} halted={m.halted} "
          f"ovr={m.ovr} err={m.err} rx={[hex(v) for v in m.rxf.q]}")
