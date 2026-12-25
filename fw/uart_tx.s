; uart_tx.s -- 8N1 UART transmitter, LSB first, idle high.
;
; Host sets PERIOD = fclk / baud before RUN (60 MHz / 115200 = 521).
; P0 = TX.
;
; All bit timing comes from PERIOD and WAITT. No instruction counting anywhere
; in the loop, so adding a line to the body cannot shift the baud rate -- it
; sets OVR instead.

        .cfg  shift_dir=0           ; LSB first, no side-set

        SET   DIRS, 0x01            ; P0 output
        SET   PINS, 0x01            ; idle high

tx_frame:
        SYS   PULL                  ; OSR <- TX FIFO, stalls until the host writes
        SYS   SYNC                  ; anchor DEADLINE to this frame
        SET   PINS, 0x00            ; start bit
        SET   X, 7                  ; JMP xnz runs the body X+1 times, so 7 -> 8 bits

tx_bit:
        WAITT                       ; end of the previous bit
        OUT   PINS, 1               ; next data bit
        JMP   xnz, tx_bit

        WAITT                       ; end of bit 7
        SET   PINS, 0x01            ; stop bit
        WAITT                       ; hold the stop bit for one period
        JMP   always, tx_frame
