/*
 * PEX-16 instruction memory.
 * Copyright (c) 2026 Vikas T, SreeHarsha MS
 * SPDX-License-Identifier: Apache-2.0
 *
 * Registered read: the address is presented combinationally and the word
 * arrives on the next clock. The core relies on that, driving the address with
 * the NEXT pc so the instruction is ready in the cycle it executes.
 *
 * This flop implementation is the fallback. An IHP SRAM macro drops in behind
 * the same interface, which is why read is registered rather than async.
 */

`default_nettype none

module pex_imem #(
    parameter DEPTH = 64,
    parameter AW    = 9
) (
    input  wire          clk,
    input  wire [AW-1:0] addr,
    input  wire [15:0]   wdata,
    input  wire          we,
    output reg  [15:0]   rdata
);

  localparam LAW = $clog2(DEPTH);

  reg [15:0] mem [0:DEPTH-1];

  wire [LAW-1:0] a = addr[LAW-1:0];

  always @(posedge clk) begin
    if (we)
      mem[a] <= wdata;
    rdata <= mem[a];
  end

`ifdef SIM
  integer i;
  initial begin
    for (i = 0; i < DEPTH; i = i + 1)
      mem[i] = 16'h0;
    rdata = 16'h0;
  end
`endif

endmodule
