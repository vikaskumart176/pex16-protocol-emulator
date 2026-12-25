# PEX-16 — a reprogrammable protocol emulator ASIC

Entry to the [Jane Street protocol emulator ASIC competition](https://blog.janestreet.com/protocol-emulator-asic-competition/).
Target: IHP 130 nm CMOS5L via [Tiny Tapeout](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/),
**8×4 tiles**, 60 MHz from the demo board's RP2350. Deadline 18 Jan 2027, 11:59pm AoE.

**PEX-16 is not a UART block plus an SPI block plus an I²C block.** It is a small
time-triggered pin engine: a 16-bit instruction set for reading pins, driving pins
and hitting deadlines exactly, with 128 instructions of program memory. A protocol
is a program, loaded over SPI after fabrication.

## Status

| Piece | State |
|---|---|
| ISA definition (`isa/pex16.yaml`) | **done** — single source of truth |
| Generator → decoder header, assembler tables, docs | **done**, with a CI drift check |
| Assembler (`tools/asm.py`) | **done** |
| Cycle-accurate golden model (`tools/pexmodel.py`) | **done** |
| UART TX firmware + end-to-end check | **done, passing** |
| Engine RTL (`pex_core`, `pex_imem`, `pex_fifo`) | **done** — 4/4 cocotb tests pass |
| RTL vs golden model, cycle-by-cycle lockstep | **done, zero mismatches** |
| **SPI host loader** (`pex_host`) | **done** — load, readback, run, halt |
| **Top-level integration** | **done** — engine wired to real pins |
| Top-level tests: load over SPI and run, write refused while running, program replacement | **4/4 passing** |
| **SPI master firmware** (`fw/spi_master.s`) | **done** — mode 0, MSB first, full duplex |
| I²C firmware | next |
| Hardening, GL sim, precheck | next |

## What is already proven

`tools/check_uart.py` runs `fw/uart_tx.s` on the golden model and decodes the
modelled TX pin the way an independent receiver would — finding the start-bit
falling edge, sampling half a bit period in, then every period after that:

```
PERIOD=  16  sent=['0x41']                      decoded ['0x41']            stop=1  PASS
PERIOD=  16  sent=['0x55','0xaa','0x0','0xff']  decoded all four            stop=1  PASS
PERIOD= 521  sent=['0x4b']   (115200 baud @ 60 MHz)                         stop=1  PASS
PERIOD=2  (body cannot fit in the period)       ovr=True — reported, not silently skewed
```

Edge offsets within a frame are **constant**, which is the whole point of the
architecture: `WAITT` does `DEADLINE += PERIOD`, never `DEADLINE = T + PERIOD`,
so a body that runs long by a few cycles cannot shift the following bit edges.

## Architecture in one paragraph

A 16-bit instruction, one per cycle, plus 0–7 idle cycles from a per-instruction
delay field. Program memory is 128 × 16, writable over SPI only while halted.
State: `X`, `Y`, an output and an input shift register with counts, a free-running
cycle counter `T` with a `DEADLINE` and a `PERIOD` register, 8 bits of `PINS` and
8 of `DIRS`, and a small `CFG`. Side-set drives one chosen pin as a free
side-effect of any instruction, and can target `DIRS` instead of `PINS` — which
is what makes I²C open-drain clocking cost nothing.

Derived from the RP2040 PIO, with four deliberate changes:

| RP2040 PIO | PEX-16 | Why |
|---|---|---|
| 32 instructions, shared by 4 state machines | **128**, one engine | A real PIO program gets ~8 words. This is a different category of device. |
| Relative delays — jitter accumulates down branch paths | **Absolute deadlines** | Bit periods are exact whichever path the body took |
| 5-bit delay, shared with side-set | Delay **plus** a 16-bit `PERIOD` | 115200 baud at 60 MHz is 521 cycles/bit — unreachable with a 5-bit delay |
| Side-set drives pin values only | Side-set targets values **or directions** | Open-drain I²C clocking for free |
| No arithmetic, zero/inequality branches only | 16-bit ALU with compare-and-branch | I²C address matching, bit-stuff counters |

## Layout

```
isa/pex16.yaml        THE source of truth for the instruction set
tools/gen_isa.py      generates src/pex_isa.vh, tools/isa_tables.py, docs/isa.md
tools/asm.py          assembler: .s -> .hex
tools/pexmodel.py     cycle-accurate golden model
tools/check_uart.py   end-to-end protocol check against the model
tools/check_spi.py    the same for SPI — exercises side-set
fw/*.s                protocol programs — the point of the chip
src/                  synthesised RTL (every file listed in info.yaml)
test/                 cocotb testbench, run by CI
docs/isa.md           GENERATED instruction reference
```

Anything marked GENERATED is rebuilt by `tools/gen_isa.py`; CI runs it with
`--check` and fails on drift. That closes the single most likely bug in a project
like this — **the assembler and the decoder disagreeing about an encoding**, which
produces firmware that works in simulation and fails in silicon.

## Build and test

```bash
python3 tools/gen_isa.py                          # regenerate from the ISA
python3 tools/asm.py fw/uart_tx.s -o build/uart_tx.hex -l
python3 tools/asm.py fw/spi_master.s -o build/spi_master.hex
python3 tools/check_uart.py && python3 tools/check_spi.py   # checks on the model
cd test && make -B                                # top-level RTL simulation
make -B -f Makefile.core                          # engine lockstep vs the model
```

## Licence

Apache-2.0, matching the Tiny Tapeout template and the IHP PDK.
