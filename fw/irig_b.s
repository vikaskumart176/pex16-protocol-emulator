; irig_b.s -- IRIG-B time code generator (DC level shift, 100 bits per second).
;
; P0 = IRIG-B out, P1 = PPS in. Host sets CFG = 0x021 and PERIOD = 0.5 ms
; (30000 at 60 MHz). Each 10 ms bit is high for 2 ms (0), 5 ms (1) or 8 ms
; (position marker).
;
; Two bits per symbol, five symbols per word from bit 15 down: 00 = 0, 10 = 1,
; 11 = marker. A frame is 20 words. The first frame starts on a PPS edge and
; the rest follow from the chip clock, so queue the first word before the PPS.

        .cfg  pinsel=1 shift_dir=1

        SET   PINS, 0x00
        SET   DIRS, 0x01

        SYS   PULL
        WAIT  PIN 1, 0
        WAIT  PIN 1, 1
        SYS   SYNC [4]              ; the only one, so every later edge counts from here.
                                    ; [4] matches the loop overhead of later frames

ib_word:
        SET   Y, 4

ib_symbol:
        SET   PINS, 0x01
        SET   X, 3
ib_2ms:
        WAITT
        JMP   xnz, ib_2ms
        OUT   PINS, 1               ; a 0 ends here
        SET   X, 5
ib_5ms:
        WAITT
        JMP   xnz, ib_5ms
        OUT   PINS, 1               ; a 1 ends here
        SET   X, 5
ib_8ms:
        WAITT
        JMP   xnz, ib_8ms
        SET   PINS, 0x00            ; a marker ends here
        SET   X, 3
ib_10ms:
        WAITT
        JMP   xnz, ib_10ms
        JMP   ynz, ib_symbol
        SYS   PULL
        JMP   always, ib_word
