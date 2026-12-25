# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Engine RTL vs the golden model, in lockstep.

Every cycle, the RTL's architectural state is compared against tools/pexmodel.py.
A mismatch is reported at the cycle it happens, not thousands of cycles later at
a wrong pin.
"""
import pathlib
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, Timer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
import check_irig_b  # noqa: E402
import check_uart_rx  # noqa: E402
import check_ws2812  # noqa: E402
from check_i2c import CFG, PERIOD, Slave  # noqa: E402
from pexmodel import Pex16  # noqa: E402

CLK_NS = 16.67  # 60 MHz


def load_hex(name):
    p = pathlib.Path(__file__).resolve().parent.parent / "build" / name
    return [int(w, 16) for w in p.read_text().split()]


async def reset(dut):
    dut.rst_n.value = 0
    dut.run_req.value = 0
    dut.halt_req.value = 0
    dut.start_pc.value = 0
    dut.pin_in.value = 0
    dut.tx_push.value = 0
    dut.rx_pop.value = 0
    dut.ld_we.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)


async def load_program(dut, words):
    """Backdoor load through the imem write port while the engine is halted."""
    for addr, w in enumerate(words):
        dut.ld_addr.value = addr
        dut.ld_data.value = w
        dut.ld_we.value = 1
        await ClockCycles(dut.clk, 1)
    dut.ld_we.value = 0
    await ClockCycles(dut.clk, 1)


async def push_tx(dut, value):
    dut.tx_wdata.value = value
    dut.tx_push.value = 1
    await ClockCycles(dut.clk, 1)
    dut.tx_push.value = 0


@cocotb.test()
async def test_reset_safe_state(dut):
    """After reset the engine is halted and every protocol pin is high-Z."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    await reset(dut)
    assert dut.halted.value == 1, "must come out of reset halted"
    assert dut.dirs.value == 0, "DIRS must be 0 so all protocol pins are high-Z"
    assert dut.ovr.value == 0
    assert dut.err.value == 0


@cocotb.test()
async def test_uart_against_model(dut):
    """Run uart_tx.s on the RTL and the model together, comparing every cycle."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    await reset(dut)

    prog = load_hex("uart_tx.hex")
    await load_program(dut, prog)

    period = 16
    dut.core.period.value = period
    await push_tx(dut, 0x41)
    await ClockCycles(dut.clk, 1)

    model = Pex16(prog)
    model.period = period
    model.txf.push(0x41)

    dut.start_pc.value = 0
    dut.run_req.value = 1
    await ClockCycles(dut.clk, 1)
    dut.run_req.value = 0
    # The RTL spends one extra cycle priming the registered-read memory.
    await ClockCycles(dut.clk, 1)
    model.run()

    mismatches = []
    edges = []
    prev_tx = None

    for cyc in range(400):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        model.step()

        got = {
            "pins": int(dut.pins.value),
            "dirs": int(dut.dirs.value),
            "x": int(dut.core.x.value),
            "deadline": int(dut.core.deadline.value),
            "osr": int(dut.core.osr.value),
        }
        exp = {
            "pins": model.pins,
            "dirs": model.dirs,
            "x": model.x,
            "deadline": model.deadline,
            "osr": model.osr,
        }
        if got != exp:
            mismatches.append((cyc, got, exp))
            if len(mismatches) > 4:
                break

        tx = got["pins"] & 1
        if prev_tx is not None and tx != prev_tx:
            edges.append((cyc, tx))
        prev_tx = tx

    if mismatches:
        lines = [f"  cycle {c}: rtl={g} model={e}" for c, g, e in mismatches]
        raise AssertionError(
            f"{len(mismatches)} state mismatch(es) vs the golden model:\n"
            + "\n".join(lines)
        )

    # Every edge after the start bit must land on a whole bit period from it.
    # Anchor on the start bit: the first falling edge out of idle-high.
    assert len(edges) >= 3, f"expected TX activity, got edges={edges}"
    falling = [c for c, lvl in edges if lvl == 0]
    assert falling, f"no start bit found, edges={edges}"
    anchor = falling[0]
    offsets = [c - anchor for c, _ in edges if c > anchor]
    bad = [o for o in offsets if o % period != 0]
    assert not bad, (
        f"bit edges not on period boundaries: offsets={offsets} "
        f"(period={period}), offending={bad}"
    )

    dut._log.info(f"lockstep OK, {len(edges)} TX edges at offsets {offsets}, retired "
                  f"{model.retired} instructions")


@cocotb.test()
async def test_halt_forces_high_z(dut):
    """A halt mid-frame must put every protocol pin back to high-Z."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    await reset(dut)
    await load_program(dut, load_hex("uart_tx.hex"))

    dut.core.period.value = 16
    await push_tx(dut, 0x55)
    dut.run_req.value = 1
    await ClockCycles(dut.clk, 1)
    dut.run_req.value = 0
    await ClockCycles(dut.clk, 20)
    assert dut.dirs.value != 0, "engine should be driving TX by now"

    dut.halt_req.value = 1
    await ClockCycles(dut.clk, 1)
    dut.halt_req.value = 0
    await ClockCycles(dut.clk, 1)
    assert dut.halted.value == 1
    assert dut.dirs.value == 0, "halt must release every protocol pin"


@cocotb.test()
async def test_spi_against_model(dut):
    """Run spi_master.s in lockstep. SCK comes entirely from side-set, so this
    catches a side-set that clobbers (or is clobbered by) an instruction's own
    pin write -- which the UART program cannot detect, as it never uses it."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    await reset(dut)

    prog = load_hex("spi_master.hex")
    await load_program(dut, prog)

    cfg = 0x0A9          # pinsel=1, side_en=1, shift_dir=1, in_base=2
    dut.core.cfg.value = cfg
    await push_tx(dut, 0xA5)
    await ClockCycles(dut.clk, 1)

    model = Pex16(prog)
    model.cfg = cfg
    model.txf.push(0xA5)

    dut.start_pc.value = 0
    dut.run_req.value = 1
    await ClockCycles(dut.clk, 1)
    dut.run_req.value = 0
    await ClockCycles(dut.clk, 1)
    model.run()

    sck_edges = 0
    prev_sck = 0
    mismatches = []

    for cyc in range(300):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        model.step()

        got = (int(dut.pins.value), int(dut.dirs.value), int(dut.core.osr.value),
               int(dut.core.x.value), int(dut.core.isr.value))
        exp = (model.pins, model.dirs, model.osr, model.x, model.isr)
        miso = (0x9D3A6 >> (cyc % 20)) & 1      # arbitrary, just has to toggle
        dut.pin_in.value = miso << 2
        model.pin_in = miso << 2
        if got != exp:
            mismatches.append((cyc, got, exp))
            if len(mismatches) > 3:
                break

        sck = (got[0] >> 1) & 1
        if sck and not prev_sck:
            sck_edges += 1
        prev_sck = sck

    if mismatches:
        lines = [f"  cycle {c}: rtl(pins,dirs,osr,x,isr)={g} model={e}"
                 for c, g, e in mismatches]
        raise AssertionError("side-set state diverged:\n" + "\n".join(lines))

    assert sck_edges >= 8, f"expected at least 8 SCK rising edges, saw {sck_edges}"
    dut._log.info(f"SPI lockstep OK, {sck_edges} SCK edges")


@cocotb.test()
async def test_i2c_against_model(dut):
    """Run i2c_master.s in lockstep with a slave on the bus. This is the only
    program that points side-set at DIRS."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    await reset(dut)

    prog = load_hex("i2c_master.hex")
    await load_program(dut, prog)
    dut.core.cfg.value = CFG
    dut.core.period.value = PERIOD
    dut.pin_in.value = 3
    await push_tx(dut, 0x5000)
    await push_tx(dut, 0xA500)
    await ClockCycles(dut.clk, 3)

    model = Pex16(prog)
    model.cfg, model.period = CFG, PERIOD
    model.pin_in = 3
    model.sync2 = [3, 3]
    model.txf.push(0x5000)
    model.txf.push(0xA500)

    dut.run_req.value = 1
    await ClockCycles(dut.clk, 1)
    dut.run_req.value = 0
    await ClockCycles(dut.clk, 1)
    model.run()

    slave = Slave()
    for cyc in range(1200):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        model.step()
        got = tuple(int(s.value) for s in (dut.pins, dut.dirs, dut.core.osr,
                                           dut.core.isr, dut.core.x, dut.core.y))
        exp = (model.pins, model.dirs, model.osr, model.isr, model.x, model.y)
        assert got == exp, f"cycle {cyc}: rtl(pins,dirs,osr,isr,x,y)={got} model={exp}"

        slave.step(slave.level(got[1] & ~got[0]))
        bus = slave.level(got[1] & ~got[0])
        dut.pin_in.value = bus
        model.pin_in = bus

    assert slave.events == ["START", 0x50, 0xA5, "STOP"], slave.events
    assert list(model.rxf.q) == [0], "both bytes should have been ACKed"


@cocotb.test()
async def test_uart_rx_against_model(dut):
    """Receive two back-to-back bytes in lockstep. Covers WAIT PIN and JMP pin."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.pin_in.value = 2
    await reset(dut)
    dut.pin_in.value = 2

    prog = load_hex("uart_rx.hex")
    await load_program(dut, prog)
    half = 16
    dut.core.cfg.value = check_uart_rx.CFG
    dut.core.period.value = half
    await ClockCycles(dut.clk, 3)

    model = Pex16(prog)
    model.cfg, model.period, model.pin_in = check_uart_rx.CFG, half, 2
    model.sync2 = [2, 2]

    dut.run_req.value = 1
    await ClockCycles(dut.clk, 1)
    dut.run_req.value = 0
    await ClockCycles(dut.clk, 1)
    model.run()

    bits = check_uart_rx.frame(0x41) + check_uart_rx.frame(0xB2)
    for cyc, level in enumerate(check_uart_rx.line(bits, 2 * half)):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        model.step()
        got = tuple(int(s.value) for s in (dut.dirs, dut.core.isr, dut.core.x,
                                           dut.core.deadline))
        exp = (model.dirs, model.isr, model.x, model.deadline)
        assert got == exp, f"cycle {cyc}: rtl(dirs,isr,x,deadline)={got} model={exp}"
        dut.pin_in.value = level << 1
        model.pin_in = level << 1

    assert list(model.rxf.q) == [0x41, 0xB2]
    assert int(dut.rxf.cnt.value) == 2


@cocotb.test()
async def test_ws2812_against_model(dut):
    """Two words in lockstep, then read the colours back off the RTL's pin."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    await reset(dut)

    prog = load_hex("ws2812.hex")
    await load_program(dut, prog)
    dut.core.period.value = check_ws2812.PERIOD
    model = Pex16(prog)
    model.period = check_ws2812.PERIOD
    words = [0xA57E, 0x12C3]
    for w in words:
        await push_tx(dut, w)
        model.txf.push(w)
    await ClockCycles(dut.clk, 1)

    dut.run_req.value = 1
    await ClockCycles(dut.clk, 1)
    dut.run_req.value = 0
    await ClockCycles(dut.clk, 1)
    model.run()

    trace = []
    for cyc in range(2600):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        model.step()
        got = tuple(int(s.value) for s in (dut.pins, dut.dirs, dut.core.osr,
                                           dut.core.x, dut.core.deadline))
        exp = (model.pins, model.dirs, model.osr, model.x, model.deadline)
        assert got == exp, f"cycle {cyc}: rtl(pins,dirs,osr,x,deadline)={got} model={exp}"
        trace.append(got[0] & got[1] & 1)

    bits = [int(high > 500) for high, _ in check_ws2812.pulses(trace)]
    assert int("".join(map(str, bits)), 2) == words[0] << 16 | words[1]


@cocotb.test()
async def test_irig_b_against_model(dut):
    """Ten IRIG-B symbols in lockstep, started by a PPS edge."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    await reset(dut)

    prog = load_hex("irig_b.hex")
    await load_program(dut, prog)
    period = 20
    dut.core.cfg.value = check_irig_b.CFG
    dut.core.period.value = period
    model = Pex16(prog)
    model.cfg, model.period = check_irig_b.CFG, period
    for w in (0b11_10_00_10_00 << 6, 0b10_00_10_10_11 << 6):
        await push_tx(dut, w)
        model.txf.push(w)
    await ClockCycles(dut.clk, 1)

    dut.run_req.value = 1
    await ClockCycles(dut.clk, 1)
    dut.run_req.value = 0
    await ClockCycles(dut.clk, 1)
    model.run()

    edges, last = [], 0
    for cyc in range(10 * 20 * period + 100):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        model.step()
        got = tuple(int(s.value) for s in (dut.pins, dut.dirs, dut.core.osr, dut.core.x,
                                           dut.core.y, dut.core.deadline))
        exp = (model.pins, model.dirs, model.osr, model.x, model.y, model.deadline)
        assert got == exp, f"cycle {cyc}: rtl(pins,dirs,osr,x,y,deadline)={got} model={exp}"
        if got[0] & 1 != last:
            last = got[0] & 1
            edges.append(cyc)
        pps = int(cyc >= 30) << check_irig_b.PPS
        dut.pin_in.value = pps
        model.pin_in = pps

    widths = [round((b - a) / (2 * period)) for a, b in zip(edges[0::2], edges[1::2])]
    assert widths == [8, 5, 2, 5, 2, 5, 2, 5, 5, 8]
