## How it works

PEX-16 is a small processor built to drive pins. A protocol is a program for it, loaded over SPI after the chip is made, so supporting a new protocol means writing new firmware rather than new hardware.

It runs one 16-bit instruction per clock and holds 128 of them. Programs have two 16-bit registers, input and output shift registers, a 16-bit ALU, 4-word TX and RX FIFOs, and eight protocol pins that can each be driven or released.

Three features do most of the work:

- **Deadline timing.** `WAITT` waits for a deadline, then moves that deadline on by exactly one `PERIOD`. A slow instruction in the loop cannot shift later bit edges. If the program misses a deadline, an overrun flag is set.
- **Side-set.** Any instruction can also set one chosen pin, so a clock line costs no extra instructions.
- **Open-drain side-set.** Side-set can change a pin's direction instead of its value. I2C needs this, because a line must be released rather than driven high.

Firmware so far:

| Program | Size | What it does |
|---|---|---|
| `fw/uart_tx.s` | 14 words | UART transmit, 8N1 |
| `fw/uart_rx.s` | 22 words | UART receive, 8N1, drops frames with a bad stop bit |
| `fw/spi_master.s` | 15 words | SPI master, mode 0, full duplex, SCK = clock / 6 |
| `fw/i2c_master.s` | 30 words | I2C master, two-byte write with ACK readback |
| `fw/ws2812.s` | 15 words | WS2812 addressable LEDs, about 790 kbit/s |
| `fw/irig_b.s` | 27 words | IRIG-B time code, DC level shift, started by a PPS edge |

The I2C program does not support reads, repeated START or clock stretching.

Each program is run on a cycle-accurate Python model and on the RTL together, and their state is compared on every clock. The full instruction set is in `docs/isa.md`.

### Host interface

The host is an SPI master in mode 0, MSB first, with SCLK no faster than a quarter of the chip clock. Each transfer is one command byte followed by 16-bit words.

| Command | Name | Words |
|---|---|---|
| `0x01` | Write program | start address, then instructions |
| `0x02` | Read program | start address, then words come back |
| `0x03` | Write register | register, value |
| `0x04` | Read status | status comes back |
| `0x05` | Run | start address |
| `0x06` | Halt | none |
| `0x07` | Push TX | data words |
| `0x08` | Pop RX | data words come back |

Registers: 0 = `PERIOD`, 1 = `CFG`, 2 = `X`, 3 = `Y`.

Program memory and registers can only be written while the engine is halted. A write during a run is refused and raises ERROR. Halting releases every protocol pin.

## How to test

This sends the letter `A` over UART at 115200 baud from `uio[0]`, with a 60 MHz clock.

1. Reset the chip. HALTED (`uo[1]`) goes high.
2. Assemble the program: `python3 tools/asm.py fw/uart_tx.s -o build/uart_tx.hex`
3. Send `0x01`, then `0x0000`, then the 14 words from `build/uart_tx.hex`.
4. Send `0x02`, then `0x0000`, and read 14 words back to check the load.
5. Send `0x03`, then `0x0000`, `0x0209`. This sets `PERIOD` to 521 clocks per bit.
6. Send `0x07`, then `0x0041`.
7. Send `0x05`, then `0x0000`. HALTED goes low and `A` appears on `uio[0]`.

Each further word pushed with `0x07` sends another character.

The UART receive, SPI, I2C and IRIG-B programs also need `CFG` set before running: `0x0041` for UART receive, `0x00A9` for SPI, `0x0039` for I2C and `0x0021` for IRIG-B.

To run the simulations, use `make -B` in `test/`, and `make -B -f Makefile.core` for the comparison against the model.

## External hardware

- An SPI master to load programs, such as the RP2350 on the demo board.
- For UART, a 3.3 V USB-serial adapter with its RX on `uio[0]`.
- For I2C, pull-up resistors to 3.3 V on SDA (`uio[0]`) and SCL (`uio[1]`), around 4.7 kΩ.

CAN, RS-485 and similar buses would also need an external transceiver.
