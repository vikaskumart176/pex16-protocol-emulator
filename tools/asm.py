#!/usr/bin/env python3
# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""PEX-16 assembler.  Usage: python3 tools/asm.py fw/uart_tx.s -o build/uart_tx.hex

Opcode tables come from tools/isa_tables.py, which is generated from
isa/pex16.yaml -- this file never hardcodes an encoding.

Syntax
    label:                      a label on its own line or before an instruction
    ; comment                   to end of line
    .cfg pinsel=1 side_en=1     assembles a SYS SETCFG with named CFG fields
    SET  PINS, 0x01             dest, imm8
    OUT  PINS, 1 SIDE 0 [1]     count, optional side-set bit, optional delay
    IN   PINS, 1
    WAIT PIN 1, 0               pin index, expected polarity
    WAITT
    JMP  xnz, tx_bit            condition name from the generated cond table
    JABS tx_frame
    MOV  DIRS, OSR              also: MOV OSR, ~OSR   /   MOV X, rev Y
    ADD  X, 5                   ALU: dest is X or Y, source is imm5 or X/Y
    CMP  X, Y
    SYS  PULL                   also SETCFG/STATUS with an immediate
"""
import argparse
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import isa_tables as T  # noqa: E402

IW = T.META["instruction_bits"]
PC_BITS = T.META["pc_bits"]
DEPTH = T.META["imem_depth"]


class AsmError(Exception):
    pass


def parse_int(tok, lineno):
    tok = tok.strip()
    try:
        return int(tok, 0)
    except ValueError:
        raise AsmError(f"line {lineno}: '{tok}' is not a number")


def fits(val, bits, lineno, what):
    if not (0 <= val < (1 << bits)):
        raise AsmError(
            f"line {lineno}: {what} = {val} does not fit in {bits} unsigned bits"
        )
    return val


def encode_word(op, operand, dly=0, side=None, lineno=0):
    """Pack op / delay / side-set / operand into one 16-bit word."""
    fits(operand, 10, lineno, "operand")
    if side is None:
        fits(dly, 3, lineno, "delay (no side-set: max 7)")
        mid = dly
    else:
        fits(dly, 2, lineno, "delay (with side-set: max 3)")
        fits(side, 1, lineno, "side-set bit")
        mid = (dly << 1) | side
    return (op << 13) | (mid << 10) | operand


SUFFIX_RE = re.compile(
    r"(?:\s*\bSIDE\s+(?P<side>[01]))?(?:\s*\[(?P<dly>\d+)\])?\s*$", re.IGNORECASE
)


def strip_suffix(body, lineno):
    """Pull a trailing 'SIDE n' and/or '[n]' off an operand string."""
    m = SUFFIX_RE.search(body)
    side = int(m.group("side")) if m.group("side") is not None else None
    dly = int(m.group("dly")) if m.group("dly") is not None else 0
    return body[: m.start()].strip(), dly, side


def lookup(table, name, lineno, what):
    key = name.strip()
    for k, v in table.items():
        if k.lower() == key.lower():
            return v
    raise AsmError(
        f"line {lineno}: unknown {what} '{key}'. Valid: {', '.join(table)}"
    )


def assemble(text):
    lines = text.splitlines()
    labels = {}
    program = []  # (lineno, mnemonic, body) after label stripping

    # pass 1: strip comments and labels, record addresses
    for lineno, raw in enumerate(lines, 1):
        line = raw.split(";")[0].rstrip()
        if not line.strip():
            continue
        while True:
            m = re.match(r"\s*([A-Za-z_]\w*)\s*:\s*(.*)$", line)
            if not m:
                break
            name, rest = m.group(1), m.group(2)
            if name in labels:
                raise AsmError(f"line {lineno}: label '{name}' defined twice")
            labels[name] = len(program)
            line = rest
        if not line.strip():
            continue
        parts = line.strip().split(None, 1)
        program.append((lineno, parts[0], parts[1] if len(parts) > 1 else ""))

    if len(program) > DEPTH:
        raise AsmError(
            f"program is {len(program)} instructions, imem holds {DEPTH}"
        )

    # pass 2: encode
    words = []
    for addr, (lineno, mnem, body) in enumerate(program):
        words.append(encode(addr, lineno, mnem.upper(), body, labels))
    return words, labels, program


def encode(addr, lineno, mnem, body, labels):
    body, dly, side = strip_suffix(body, lineno)

    if mnem == ".CFG":
        val = 0
        for item in body.split():
            if "=" not in item:
                raise AsmError(f"line {lineno}: .cfg needs field=value, got '{item}'")
            field, v = item.split("=", 1)
            r = None
            for k, rng in T.CFG_BITS.items():
                if k.lower() == field.strip().lower():
                    r = rng
                    break
            if r is None:
                raise AsmError(
                    f"line {lineno}: unknown CFG field '{field}'. "
                    f"Valid: {', '.join(T.CFG_BITS)}"
                )
            n = parse_int(v, lineno)
            w = r["hi"] - r["lo"] + 1
            fits(n, w, lineno, f"CFG.{field}")
            if r["lo"] > 5:
                raise AsmError(
                    f"line {lineno}: CFG.{field} is above bit 5, which SYS SETCFG "
                    f"cannot reach. Set it from the host with WR_REG CFG."
                )
            val |= n << r["lo"]
        fits(val, 6, lineno, "CFG value")
        operand = (T.SYS_SUBOP["SETCFG"] << 6) | val
        return encode_word(T.OPCODES["SYS"], operand, dly, side, lineno)

    if mnem == "SET":
        dest, imm = split2(body, lineno, "SET dest, imm8")
        d = lookup(T.DEST2, dest, lineno, "SET destination")
        v = fits(parse_int(imm, lineno), 8, lineno, "SET immediate")
        return encode_word(T.OPCODES["SET"], (d << 8) | v, dly, side, lineno)

    if mnem in ("OUT", "IN"):
        dest, cnt = split2(body, lineno, f"{mnem} reg, count")
        table = T.DEST2 if mnem == "OUT" else T.MOVREG
        d = lookup(table, dest, lineno, f"{mnem} register")
        if mnem == "IN" and d > 3:
            raise AsmError(f"line {lineno}: IN source must be PINS/DIRS/X/Y")
        n = parse_int(cnt, lineno)
        if not 1 <= n <= 16:
            raise AsmError(f"line {lineno}: {mnem} count must be 1..16, got {n}")
        return encode_word(
            T.OPCODES[mnem], (d << 8) | (n - 1), dly, side, lineno
        )

    if mnem == "WAITT":
        if body.strip():
            raise AsmError(f"line {lineno}: WAITT takes no operands")
        operand = T.WAIT_MODE["TIME"] << 8
        return encode_word(T.OPCODES["WAIT"], operand, dly, side, lineno)

    if mnem == "WAIT":
        m = re.match(r"PIN\s+(\S+)\s*,\s*(\S+)$", body.strip(), re.IGNORECASE)
        if not m:
            raise AsmError(f"line {lineno}: expected 'WAIT PIN <pin>, <polarity>'")
        pin = fits(parse_int(m.group(1), lineno), 3, lineno, "pin index")
        pol = fits(parse_int(m.group(2), lineno), 1, lineno, "polarity")
        operand = (T.WAIT_MODE["PIN"] << 8) | (pol << 7) | pin
        return encode_word(T.OPCODES["WAIT"], operand, dly, side, lineno)

    if mnem == "JMP":
        cond, target = split2(body, lineno, "JMP cond, label")
        c = lookup(T.JMP_COND, cond, lineno, "jump condition")
        dest = resolve(target, labels, lineno)
        off = dest - (addr + 1)
        if not -64 <= off <= 63:
            raise AsmError(
                f"line {lineno}: branch to '{target.strip()}' is {off} words away; "
                f"JMP reaches -64..+63. Use JABS for a long jump."
            )
        return encode_word(
            T.OPCODES["JMP"], (c << 7) | (off & 0x7F), dly, side, lineno
        )

    if mnem == "JABS":
        dest = resolve(body, labels, lineno)
        fits(dest, PC_BITS, lineno, "JABS target")
        return encode_word(
            T.OPCODES["SYS"], (1 << 9) | dest, dly, side, lineno
        )

    if mnem == "MOV":
        dst, src = split2(body, lineno, "MOV dest, src")
        d = lookup(T.MOVREG, dst, lineno, "MOV destination")
        src = src.strip()
        tr = T.TRANSFORM["none"]
        if src.startswith("~"):
            tr, src = T.TRANSFORM["inv"], src[1:].strip()
        elif src.lower().startswith("rev "):
            tr, src = T.TRANSFORM["rev"], src[4:].strip()
        s = lookup(T.MOVREG, src, lineno, "MOV source")
        return encode_word(
            T.OPCODES["MOV"], (d << 7) | (s << 4) | (tr << 2), dly, side, lineno
        )

    if mnem in T.ALU_FUNC:
        dst, src = split2(body, lineno, f"{mnem} dest, src")
        dst = dst.strip().upper()
        if dst not in ("X", "Y"):
            raise AsmError(f"line {lineno}: ALU destination must be X or Y")
        dbit = 0 if dst == "X" else 1
        src = src.strip().upper()
        if src in ("X", "Y"):
            srcsel, imm = 1, (0 if src == "X" else 1)
        else:
            srcsel = 0
            imm = fits(parse_int(src, lineno), 5, lineno, "ALU immediate")
        operand = (T.ALU_FUNC[mnem] << 7) | (dbit << 6) | (srcsel << 5) | imm
        return encode_word(T.OPCODES["ALU"], operand, dly, side, lineno)

    if mnem == "SYS":
        parts = body.strip().split(None, 1)
        if not parts:
            raise AsmError(f"line {lineno}: SYS needs a subop")
        sub = lookup(T.SYS_SUBOP, parts[0], lineno, "SYS subop")
        imm = 0
        if parts[0].upper() in ("SETCFG", "STATUS"):
            if len(parts) < 2:
                raise AsmError(f"line {lineno}: SYS {parts[0]} needs an immediate")
            imm = fits(parse_int(parts[1], lineno), 6, lineno, "SYS immediate")
        elif len(parts) > 1:
            raise AsmError(f"line {lineno}: SYS {parts[0]} takes no operand")
        return encode_word(
            T.OPCODES["SYS"], (sub << 6) | imm, dly, side, lineno
        )

    raise AsmError(f"line {lineno}: unknown instruction '{mnem}'")


def split2(body, lineno, form):
    if "," not in body:
        raise AsmError(f"line {lineno}: expected '{form}'")
    a, b = body.split(",", 1)
    return a, b


def resolve(tok, labels, lineno):
    tok = tok.strip()
    if tok in labels:
        return labels[tok]
    try:
        return int(tok, 0)
    except ValueError:
        raise AsmError(f"line {lineno}: unknown label '{tok}'")


def main():
    ap = argparse.ArgumentParser(description="PEX-16 assembler")
    ap.add_argument("source")
    ap.add_argument("-o", "--output")
    ap.add_argument("-l", "--listing", action="store_true",
                    help="print an address/word/source listing")
    args = ap.parse_args()

    text = pathlib.Path(args.source).read_text()
    try:
        words, labels, program = assemble(text)
    except AsmError as e:
        print(f"{args.source}: {e}", file=sys.stderr)
        return 1

    if args.listing:
        rev = {v: k for k, v in labels.items()}
        for addr, (w, (lineno, mnem, body)) in enumerate(zip(words, program)):
            tag = f"{rev[addr]}:" if addr in rev else ""
            print(f"{addr:03x}  {w:04x}  {tag:<12} {mnem} {body}".rstrip())
        print(f"\n{len(words)} instructions, {DEPTH - len(words)} words free")

    if args.output:
        out = pathlib.Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("".join(f"{w:04x}\n" for w in words))
        print(f"wrote {out} ({len(words)} instructions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
