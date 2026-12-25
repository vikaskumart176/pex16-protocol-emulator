# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer


@cocotb.test()
async def test_project(dut):
    dut._log.info("Start")

    # Set the clock period to 10 us (100 KHz)
    clock = Clock(dut.clk, 16.67, unit="ns")   # 60 MHz
    cocotb.start_soon(clock.start())

    # Reset
    dut._log.info("Reset")
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1

    dut._log.info("Test project behavior")

    # Skeleton check: the heartbeat counter advances and every protocol pin
    # stays high-Z, which is the safe state the real engine must also hold.
    assert dut.uio_oe.value == 0, "protocol pins must be high-Z"

    # Settle after the clock edge before sampling: reading straight after
    # ClockCycles races the non-blocking update.
    await Timer(1, unit="ns")
    before = int(dut.uo_out.value)
    await ClockCycles(dut.clk, 5)
    await Timer(1, unit="ns")
    after = int(dut.uo_out.value)
    assert after == (before + 5) % 256, f"heartbeat {before} -> {after}"
    assert dut.uio_oe.value == 0, "protocol pins must stay high-Z"
