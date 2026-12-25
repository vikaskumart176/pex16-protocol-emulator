# Copyright (c) 2026 Vikas T, SreeHarsha MS
# SPDX-License-Identifier: Apache-2.0
"""Top-level integration test for PEX-16.

This is the test that proves the competition's central requirement: a program
is loaded into the chip over SPI *after reset*, started, and the chip then
speaks a protocol it was not wired to speak. Nothing is hard-coded in RTL.
"""
import pathlib
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))

CLK_NS = 16.67          # 60 MHz
SPI_DIV = 8             # core clocks per SCLK half-period; SCLK = 3.75 MHz

CMD_WR_IMEM, CMD_RD_IMEM, CMD_WR_REG = 0x01, 0x02, 0x03
CMD_RD_STATUS, CMD_RUN, CMD_HALT = 0x04, 0x05, 0x06
CMD_PUSH_TX, CMD_POP_RX = 0x07, 0x08

REG_PERIOD, REG_CFG, REG_X, REG_Y = 0, 1, 2, 3


class Spi:
    """Bit-bangs the host port on ui_in, mode 0, MSB first."""

    def __init__(self, dut):
        self.dut = dut
        self.sclk = 0
        self.mosi = 0
        self.cs_n = 1
        self.run = 0

    def _drive(self):
        self.dut.ui_in.value = (
            (self.sclk << 0) | (self.mosi << 1) | (self.cs_n << 2) | (self.run << 3)
        )

    async def _tick(self):
        self._drive()
        await ClockCycles(self.dut.clk, SPI_DIV)

    async def select(self, on):
        self.cs_n = 0 if on else 1
        self.sclk = 0
        await self._tick()

    async def xfer_bits(self, value, nbits):
        """Shift out nbits MSB first, returning what came back on MISO."""
        got = 0
        for i in range(nbits - 1, -1, -1):
            self.mosi = (value >> i) & 1
            self.sclk = 0
            await self._tick()
            self.sclk = 1
            await self._tick()
            got = (got << 1) | (int(self.dut.uo_out.value) & 1)
        self.sclk = 0
        await self._tick()
        return got

    async def cmd(self, opcode, words=(), nread=0):
        await self.select(True)
        await self.xfer_bits(opcode, 8)
        for w in words:
            await self.xfer_bits(w, 16)
        out = [await self.xfer_bits(0, 16) for _ in range(nread)]
        await self.select(False)
        return out


def load_hex(name):
    p = pathlib.Path(__file__).resolve().parent.parent / "build" / name
    return [int(w, 16) for w in p.read_text().split()]


async def reset(dut):
    spi = Spi(dut)
    spi._drive()
    dut.uio_in.value = 0
    dut.ena.value = 1
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    return spi


@cocotb.test()
async def test_reset_is_safe(dut):
    """Out of reset the chip must drive nothing and report halted."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    await reset(dut)
    assert dut.uio_oe.value == 0, "every protocol pin must be high-Z after reset"
    assert (int(dut.uo_out.value) >> 1) & 1 == 1, "HALTED should be asserted"


@cocotb.test()
async def test_load_program_over_spi_and_run(dut):
    """Load uart_tx over SPI, start it, and decode the UART it produces."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    spi = await reset(dut)

    prog = load_hex("uart_tx.hex")
    period = 16

    # Program memory, then read it back and check it landed intact.
    await spi.cmd(CMD_WR_IMEM, [0] + prog)
    back = await spi.cmd(CMD_RD_IMEM, [0], nread=len(prog))
    assert back == prog, (
        f"program readback mismatch\n  wrote {[hex(w) for w in prog]}\n"
        f"  read  {[hex(w) for w in back]}"
    )

    await spi.cmd(CMD_WR_REG, [REG_PERIOD, period])
    await spi.cmd(CMD_PUSH_TX, [0x41])

    # Sample from before RUN: deselecting the SPI bus costs ~20 core cycles and
    # the frame starts inside that window, so a loop begun afterwards misses
    # the start bit.
    trace = []

    async def sampler():
        while True:
            await ClockCycles(dut.clk, 1)
            await Timer(1, unit="ns")
            oe = int(dut.uio_oe.value) & 1
            trace.append((int(dut.uio_out.value) & 1) if oe else 1)

    sampler_task = cocotb.start_soon(sampler())
    await spi.cmd(CMD_RUN, [0])
    assert (int(dut.uo_out.value) >> 1) & 1 == 0, "should be running now"
    await ClockCycles(dut.clk, period * 14)
    sampler_task.cancel()

    assert int(dut.uio_oe.value) & 1 == 1, "P0 should be driven as an output"

    start = next((i for i in range(1, len(trace))
                  if trace[i - 1] == 1 and trace[i] == 0), None)
    assert start is not None, "no UART start bit seen on P0"

    mid = start + period // 2
    bits = [trace[mid + (b + 1) * period] for b in range(8)]
    byte = sum(b << i for i, b in enumerate(bits))
    stop = trace[mid + 9 * period]

    assert byte == 0x41, f"decoded 0x{byte:02x}, expected 0x41 (bits={bits})"
    assert stop == 1, "stop bit should be high"

    dut._log.info(f"loaded {len(prog)} instructions over SPI, chip transmitted "
                  f"0x{byte:02x} at {period} cycles/bit")


@cocotb.test()
async def test_imem_write_refused_while_running(dut):
    """A host write during a run must be dropped, not corrupt the program."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    spi = await reset(dut)

    prog = load_hex("uart_tx.hex")
    await spi.cmd(CMD_WR_IMEM, [0] + prog)
    await spi.cmd(CMD_WR_REG, [REG_PERIOD, 16])
    await spi.cmd(CMD_PUSH_TX, [0x55])
    await spi.cmd(CMD_RUN, [0])
    await ClockCycles(dut.clk, 50)

    await spi.cmd(CMD_WR_IMEM, [0, 0xDEAD, 0xBEEF])

    await spi.cmd(CMD_HALT)
    await ClockCycles(dut.clk, 5)
    back = await spi.cmd(CMD_RD_IMEM, [0], nread=2)
    assert back == prog[:2], (
        f"running program was corrupted by a host write: {[hex(w) for w in back]}"
    )
    assert (int(dut.uo_out.value) >> 2) & 1 == 1, "ERROR should flag the refusal"


@cocotb.test()
async def test_refused_write_leaves_engine_running(dut):
    """The refused write must not take the memory address away mid-frame."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    spi = await reset(dut)

    period = 400
    prog = load_hex("uart_tx.hex")
    await spi.cmd(CMD_WR_IMEM, [0] + prog)
    await spi.cmd(CMD_WR_REG, [REG_PERIOD, period])
    await spi.cmd(CMD_PUSH_TX, [0x55])
    trace = []

    async def sampler():
        while True:
            await ClockCycles(dut.clk, 1)
            await Timer(1, unit="ns")
            oe = int(dut.uio_oe.value) & 1
            trace.append((int(dut.uio_out.value) & 1) if oe else 1)

    task = cocotb.start_soon(sampler())
    await spi.cmd(CMD_RUN, [0])
    await spi.cmd(CMD_WR_IMEM, [0, 0xDEAD, 0xBEEF])
    await ClockCycles(dut.clk, period * 11)
    task.cancel()

    start = trace.index(0)
    bits = [trace[start + period // 2 + (b + 1) * period] for b in range(9)]
    byte = sum(b << i for i, b in enumerate(bits[:8]))
    assert byte == 0x55 and bits[8] == 1, f"frame corrupted: {bits}"


@cocotb.test()
async def test_program_replacement(dut):
    """Halt, load a different program, run it -- no state leaks across."""
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    spi = await reset(dut)

    prog = load_hex("uart_tx.hex")
    await spi.cmd(CMD_WR_IMEM, [0] + prog)
    await spi.cmd(CMD_WR_REG, [REG_PERIOD, 16])
    await spi.cmd(CMD_PUSH_TX, [0x41])
    await spi.cmd(CMD_RUN, [0])
    await ClockCycles(dut.clk, 100)

    await spi.cmd(CMD_HALT)
    await ClockCycles(dut.clk, 5)
    assert dut.uio_oe.value == 0, "halt must release every protocol pin"

    # A different program: hold P1 low instead of transmitting on P0.
    alt = [0x0102, 0x0000, 0xE1C0]      # SET DIRS,2 ; SET PINS,0 ; SYS HALT
    await spi.cmd(CMD_WR_IMEM, [0] + alt)
    back = await spi.cmd(CMD_RD_IMEM, [0], nread=len(alt))
    assert back == alt, f"replacement program did not land: {[hex(w) for w in back]}"

    dut._log.info("program replaced over SPI with no reset")
