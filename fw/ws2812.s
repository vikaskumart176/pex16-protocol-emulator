; ws2812.s -- WS2812 addressable LED driver.
;
; P0 = data. No clock line: a bit is a high pulse, short for a 0 and long for
; a 1. Host sets PERIOD = 19 at 60 MHz, a quarter of a bit (about 790 kbit/s).
;
; Colours go out green, red, blue, MSB first, packed into 16-bit words, so
; three words make two LEDs. Keep the FIFO fed during a frame. Then leave it
; empty for 300 us and the strip shows the new colours.

        .cfg  shift_dir=1

        SET   PINS, 0x00
        SET   DIRS, 0x01

ws_word:
        SYS   PULL
        SYS   SYNC
        SET   X, 15

ws_bit:
        SET   PINS, 0x01            ; every bit starts high
        WAITT [2]                   ; [2] trims the pulses to suit old and new LEDs
        OUT   PINS, 1               ; a 0 drops here
        WAITT [2]
        SET   PINS, 0x00            ; a 1 drops here
        WAITT
        WAITT
        JMP   xnz, ws_bit
        JMP   always, ws_word
