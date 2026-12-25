; spi_master.s -- SPI master, mode 0, MSB first, full duplex.
;
; P0 = MOSI, P1 = SCK, P2 = MISO, P3 = CS_N. Host sets CFG = 0x0A9.
;
; SCK comes from side-set at clock / 6 (10 MHz at 60 MHz). Input pins are seen
; two clocks late, so MISO is sampled near the end of SCK high. That leaves the
; slave about 33 ns to answer; a 3-clock loop reads the previous bit instead.

        SET   PINS, 0x08 SIDE 0     ; CS_N high before it is driven, or it glitches low
        SET   DIRS, 0x0B SIDE 0

spi_byte:
        SYS   PULL       SIDE 0
        MOV   X, OSR     SIDE 0     ; left-align: MSB-first shifting starts at bit 15
        SHL   X, 8       SIDE 0
        MOV   OSR, X     SIDE 0
        SET   PINS, 0x00 SIDE 0     ; assert CS_N
        SET   X, 7       SIDE 0

spi_bit:
        OUT   PINS, 1    SIDE 0 [2]
        SYS   NOP        SIDE 1
        IN    PINS, 1    SIDE 1
        JMP   xnz, spi_bit SIDE 1

        SYS   PUSH       SIDE 0
        SET   PINS, 0x08 SIDE 0     ; release CS_N
        JMP   always, spi_byte SIDE 0
