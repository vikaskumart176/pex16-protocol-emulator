; uart_rx.s -- 8N1 UART receiver, LSB first.
;
; P1 = RX. Host sets CFG = 0x041 and PERIOD = half a bit (260 -> 115200 at 60 MHz).
; Each byte goes to the RX FIFO. A frame with a bad stop bit is dropped and
; sets STATUS to 1.

        .cfg  pinsel=1 shift_dir=0

        SET   DIRS, 0x00

rx_frame:
        WAIT  PIN 1, 1              ; line must be idle first, or a break looks like a start
        WAIT  PIN 1, 0
        SYS   SYNC                  ; time everything from the start edge
        WAITT
        JMP   pin, rx_frame         ; high again mid start bit: it was a glitch
        SET   X, 7

rx_bit:
        WAITT
        WAITT                       ; two halves, lands mid bit
        IN    PINS, 1
        JMP   xnz, rx_bit

        WAITT
        WAITT
        JMP   pin, rx_good
        SYS   STATUS 1
        JMP   always, rx_frame

rx_good:
        MOV   X, ISR                ; shifting right leaves the byte in the top half
        SHR   X, 8
        MOV   ISR, X
        SYS   PUSH
        JMP   always, rx_frame
