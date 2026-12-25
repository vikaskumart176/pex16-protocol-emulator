; spi_master.s -- SPI master, mode 0 (CPOL=0, CPHA=0), MSB first, full duplex.
;
; P0 = MOSI, P1 = SCK, P2 = MISO, P3 = CS_N
;
; The host must set CFG before RUN:
;   pinsel=1 (SCK is the side-set pin), side_en=1, side_tgt=0 (side-set drives
;   PINS), shift_dir=1 (MSB first), in_base=2 (IN samples MISO)
;   -> CFG = 0x0A9
;
; SCK is driven entirely by side-set, so clocking costs no instructions of its
; own: one bit is OUT + IN + JMP = 3 cycles, giving SCK = fclk/3 = 20 MHz at
; 60 MHz. Modes 1-3 are this same program with the SIDE values and the IN/OUT
; order permuted -- four protocols, one piece of silicon.
;
; With side_en set, bit 10 of every instruction is the side-set bit, so each
; instruction states its SIDE explicitly rather than relying on the default.

        SET   DIRS, 0x0B SIDE 0     ; P0, P1, P3 outputs; P2 input
        SET   PINS, 0x08 SIDE 0     ; CS_N high, SCK low, MOSI low

spi_byte:
        SYS   PULL       SIDE 0     ; wait for a byte from the host
        ; OSR is 16 bits and MSB-first shifting takes bit 15 first, so a byte
        ; arriving as 0x00nn must be left-aligned to 0xnn00 before it goes out.
        ; Three cycles once per byte, not per bit.
        MOV   X, OSR     SIDE 0
        SHL   X, 8       SIDE 0
        MOV   OSR, X     SIDE 0
        SET   PINS, 0x00 SIDE 0     ; assert CS_N
        SET   X, 7                  ; 8 bits: JMP xnz runs the body X+1 times

spi_bit:
        OUT   PINS, 1    SIDE 0     ; drive MOSI, hold SCK low
        IN    PINS, 1    SIDE 1     ; sample MISO, raise SCK
        JMP   xnz, spi_bit SIDE 1   ; hold SCK high across the branch

        SYS   PUSH       SIDE 0     ; received byte -> RX FIFO, SCK low
        SET   PINS, 0x08 SIDE 0     ; release CS_N
        JMP   always, spi_byte SIDE 0
