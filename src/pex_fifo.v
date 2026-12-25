/*
 * PEX-16 TX/RX FIFO -- 4 x 16, combinational read of the head.
 * Copyright (c) 2026 Vikas T, SreeHarsha MS
 * SPDX-License-Identifier: Apache-2.0
 *
 * The head is visible on rdata without a pop, so the engine can load OSR and
 * advance the FIFO on the same edge the PULL retires.
 */

`default_nettype none

module pex_fifo #(
    parameter DEPTH = 4
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] wdata,
    input  wire        push,
    output wire [15:0] rdata,
    input  wire        pop,
    output wire        empty,
    output wire        full,
    output wire [2:0]  count
);

  localparam PW = $clog2(DEPTH);

  reg [15:0] mem [0:DEPTH-1];
  reg [PW-1:0] rptr, wptr;
  reg [2:0]    cnt;

  assign rdata = mem[rptr];
  assign empty = (cnt == 3'b0);
  assign full  = (cnt == DEPTH[2:0]);
  assign count = cnt;

  wire do_push = push && !full;
  wire do_pop  = pop  && !empty;

  always @(posedge clk) begin
    if (!rst_n) begin
      rptr <= 0;
      wptr <= 0;
      cnt  <= 3'b0;
    end else begin
      if (do_push) begin
        mem[wptr] <= wdata;
        wptr      <= wptr + 1'b1;
      end
      if (do_pop)
        rptr <= rptr + 1'b1;

      case ({do_push, do_pop})
        2'b10:   cnt <= cnt + 3'd1;
        2'b01:   cnt <= cnt - 3'd1;
        default: ;
      endcase
    end
  end

endmodule
