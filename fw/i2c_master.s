; i2c_master.s -- I2C master, two-byte write (address+W, data).
;
; P0 = SDA, P1 = SCL, both open-drain: PINS stays 0, DIRS pulls low or releases.
; Host sets CFG = 0x039, PERIOD = half a bit (300 -> 100 kHz at 60 MHz),
; and queues each byte as byte << 8. ACK bits come back in the RX FIFO, 0 = ACK.
;
; SIDE 1 pulls SCL low. On WAITT it takes effect when the wait ends, not before.

        .cfg  pinsel=1 side_en=1 side_tgt=1 shift_dir=1

        SET   PINS, 0x00 SIDE 0
        SET   DIRS, 0x00 SIDE 0

i2c_xfer:
        SYS   PULL       SIDE 0     ; wait here, before START, so an idle bus is free
        SET   X, 1       SIDE 0     ; 2 bytes
        SYS   SYNC       SIDE 0
        SET   DIRS, 0x01 SIDE 0     ; START
        WAITT            SIDE 1
        JMP   always, i2c_send SIDE 1

i2c_next:
        SYS   PULL       SIDE 1
        SYS   SYNC       SIDE 1     ; host may have been slow, restart the bit clock

i2c_send:
        MOV   OSR, ~OSR  SIDE 1     ; data 1 = release the line
        SET   Y, 7       SIDE 1

i2c_bit:
        OUT   DIRS, 1    SIDE 1
        WAITT            SIDE 0     ; low half, then release SCL
        WAITT            SIDE 1     ; high half, then pull SCL low
        JMP   ynz, i2c_bit SIDE 1

        SET   DIRS, 0x00 SIDE 1     ; hand SDA to the slave
        WAITT            SIDE 0
        WAITT            SIDE 0
        IN    PINS, 1    SIDE 1     ; sample ACK at the end of the high half
        JMP   xnz, i2c_next SIDE 1

        SET   DIRS, 0x01 SIDE 1
        WAITT            SIDE 0
        WAITT            SIDE 0
        SET   DIRS, 0x00 SIDE 0     ; STOP
        WAITT            SIDE 0
        WAITT            SIDE 0     ; bus free time
        SYS   PUSH       SIDE 0
        JMP   always, i2c_xfer SIDE 0
