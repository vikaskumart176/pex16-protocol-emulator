/*
 * Copyright (c) 2026 Vikas T, SreeHarsha MS
 * SPDX-License-Identifier: Apache-2.0
 *
 * PEX-16 host interface -- SPI slave, mode 0, MSB first.
 *
 * This is how a program gets into the chip after fabrication, so it is the
 * part the whole design exists to support.
 *
 * SCLK is asynchronous to the core clock, so rather than build a true
 * multi-clock design the bus is oversampled: SCLK, MOSI and CS_N each pass
 * through a 2-flop synchroniser and edges are detected in the core domain.
 * That needs SCLK <= fclk/4; at 60 MHz core that allows 15 MHz SCLK, and the
 * loader runs comfortably at 10 MHz.
 *
 * Framing: CS_N low starts a transaction. The first 8 bits are the command.
 * Everything after that is a stream of 16-bit words whose meaning the command
 * fixes. CS_N high ends it.
 *
 *   0x01 WR_IMEM   word0 = start address, then instruction words (halted only)
 *   0x02 RD_IMEM   word0 = start address, then words shifted out (halted only)
 *   0x03 WR_REG    word0 = register id, word1 = value        (halted only)
 *   0x04 RD_STATUS words shifted out
 *   0x05 RUN       word0 = start pc
 *   0x06 HALT      no words
 *   0x07 PUSH_TX   word0..n pushed into the TX FIFO           (any time)
 *   0x08 POP_RX    words shifted out of the RX FIFO           (any time)
 *
 * Instruction memory is single-ported, so writes are accepted only while the
 * engine is halted. A write attempted while running is dropped and sets
 * ERR_BUSY rather than corrupting a running program.
 */

`default_nettype none

module pex_host (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        sclk_pin,
    input  wire        mosi_pin,
    input  wire        cs_n_pin,
    output reg         miso,

    output reg  [8:0]  imem_addr,
    output wire [15:0] imem_wdata,
    output wire        imem_we,
    output wire        imem_sel,
    input  wire [15:0] imem_rdata,

    output reg         run_req,
    output reg         halt_req,
    output reg  [8:0]  start_pc,
    input  wire        halted,

    output reg  [1:0]  reg_sel,
    output reg  [15:0] reg_wdata,
    output reg         reg_we,

    output wire [15:0] tx_wdata,
    output wire        tx_push,
    input  wire [15:0] rx_rdata,
    output wire        rx_pop,
    input  wire        rx_empty,

    input  wire [15:0] status_in,
    output reg         err_busy
);

  localparam CMD_WR_IMEM   = 8'h01;
  localparam CMD_RD_IMEM   = 8'h02;
  localparam CMD_WR_REG    = 8'h03;
  localparam CMD_RD_STATUS = 8'h04;
  localparam CMD_RUN       = 8'h05;
  localparam CMD_HALT      = 8'h06;
  localparam CMD_PUSH_TX   = 8'h07;
  localparam CMD_POP_RX    = 8'h08;

  reg [2:0] sclk_s, mosi_s, cs_s;
  always @(posedge clk) begin
    sclk_s <= {sclk_s[1:0], sclk_pin};
    mosi_s <= {mosi_s[1:0], mosi_pin};
    cs_s   <= {cs_s[1:0], cs_n_pin};
  end

  wire sclk_rise = (sclk_s[2:1] == 2'b01);
  wire sclk_fall = (sclk_s[2:1] == 2'b10);
  wire cs_active = ~cs_s[1];
  wire cs_start  = (cs_s[2:1] == 2'b10);
  wire mosi      = mosi_s[1];

  localparam ST_CMD  = 2'd0;
  localparam ST_ARG  = 2'd1;
  localparam ST_DATA = 2'd2;

  reg [1:0]  state;
  reg [4:0]  bitcnt;
  reg [15:0] shreg;
  reg [7:0]  cmd;
  reg [15:0] txreg;

  // Must come after shreg: referencing a reg before its declaration makes it
  // an implicit net, and the whole word silently reads as z.
  wire [15:0] shin = {shreg[14:0], mosi};

  // Decoded from the byte arriving now, not from the registered cmd, so the
  // state after the command byte is chosen before cmd has been latched.
  wire [7:0] newcmd = shin[7:0];
  wire newcmd_has_arg = (newcmd == CMD_WR_IMEM) || (newcmd == CMD_RD_IMEM) ||
                        (newcmd == CMD_WR_REG)  || (newcmd == CMD_RUN);

  wire cmd_is_read = (cmd == CMD_RD_IMEM) || (cmd == CMD_RD_STATUS) ||
                     (cmd == CMD_POP_RX);

  wire word_done = cs_active && sclk_rise && (bitcnt == 5'd15) && (state == ST_DATA);

  // halted: a refused access must not steal the address from a running engine
  assign imem_sel   = cs_active && halted &&
                      ((cmd == CMD_WR_IMEM) || (cmd == CMD_RD_IMEM));
  assign imem_we    = word_done && (cmd == CMD_WR_IMEM) && halted;
  assign imem_wdata = shin;
  assign tx_push    = word_done && (cmd == CMD_PUSH_TX);
  assign tx_wdata   = shin;
  assign rx_pop     = word_done && (cmd == CMD_POP_RX);

  always @(posedge clk) begin
    if (!rst_n) begin
      state      <= ST_CMD;
      bitcnt     <= 5'b0;
      shreg      <= 16'b0;
      cmd        <= 8'b0;
      txreg      <= 16'b0;
      miso       <= 1'b0;
      imem_addr  <= 9'b0;
      run_req    <= 1'b0;
      halt_req   <= 1'b0;
      start_pc   <= 9'b0;
      reg_sel    <= 2'b0;
      reg_wdata  <= 16'b0;
      reg_we     <= 1'b0;
      err_busy   <= 1'b0;
    end else begin
      reg_we  <= 1'b0;
      run_req <= 1'b0;

      if (!cs_active) begin
        state    <= ST_CMD;
        bitcnt   <= 5'b0;
        halt_req <= 1'b0;
        miso     <= 1'b0;
      end else begin
        if (cs_start) begin
          state    <= ST_CMD;
          bitcnt   <= 5'b0;
          shreg    <= 16'b0;
        end

        if (sclk_rise) begin
          shreg  <= shin;
          bitcnt <= bitcnt + 5'd1;

          case (state)
            ST_CMD: begin
              if (bitcnt == 5'd7) begin
                cmd    <= newcmd;
                bitcnt <= 5'b0;
                // No argument word means the next word is already payload.
                state  <= newcmd_has_arg ? ST_ARG : ST_DATA;

                if (newcmd == CMD_HALT)
                  halt_req <= 1'b1;
              end
            end

            ST_ARG: begin
              if (bitcnt == 5'd15) begin
                bitcnt <= 5'b0;
                state  <= ST_DATA;
                case (cmd)
                  CMD_WR_IMEM, CMD_RD_IMEM: imem_addr <= shin[8:0];
                  CMD_WR_REG:               reg_sel   <= shin[1:0];
                  CMD_RUN: begin
                    start_pc <= shin[8:0];
                    run_req  <= 1'b1;
                  end
                  default: ;
                endcase
              end
            end

            ST_DATA: begin
              if (bitcnt == 5'd15) begin
                bitcnt <= 5'b0;
                case (cmd)
                  CMD_WR_IMEM: begin
                    if (halted) imem_addr <= imem_addr + 9'd1;
                    else        err_busy  <= 1'b1;
                  end
                  CMD_RD_IMEM: imem_addr <= imem_addr + 9'd1;
                  CMD_WR_REG: begin
                    if (halted) begin
                      reg_wdata <= shin;
                      reg_we    <= 1'b1;
                    end else begin
                      err_busy <= 1'b1;
                    end
                  end
                  default: ;
                endcase
              end
            end

            default: ;
          endcase
        end

        // MISO changes on the falling edge so the master samples it cleanly
        // on the next rising edge (mode 0).
        if (sclk_fall) begin
          if (cmd_is_read && (state == ST_DATA)) begin
            if (bitcnt == 5'd0) begin
              // Word boundary: latch the next outgoing word and drive its MSB.
              case (cmd)
                CMD_RD_IMEM: begin
                  txreg <= {imem_rdata[14:0], 1'b0};
                  miso  <= imem_rdata[15];
                end
                CMD_RD_STATUS: begin
                  txreg <= {status_in[14:0], 1'b0};
                  miso  <= status_in[15];
                end
                default: begin
                  txreg <= rx_empty ? 16'hFFFE : {rx_rdata[14:0], 1'b0};
                  miso  <= rx_empty ? 1'b1 : rx_rdata[15];
                end
              endcase
            end else begin
              miso  <= txreg[15];
              txreg <= {txreg[14:0], 1'b0};
            end
          end else begin
            miso <= 1'b0;
          end
        end
      end
    end
  end

endmodule
