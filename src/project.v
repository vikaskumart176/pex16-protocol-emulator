/*
 * PEX-16 protocol emulator -- top level.
 * Copyright (c) 2026 Vikas T
 * SPDX-License-Identifier: Apache-2.0
 *
 * Skeleton: pins are held in their safe state (every bidirectional pin high-Z)
 * while the engine is being built. Replaced by the real core in the next step.
 */

`default_nettype none

module tt_um_vikaskumart176_pex16 (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

  reg [7:0] heartbeat;

  always @(posedge clk) begin
    if (!rst_n)
      heartbeat <= 8'b0;
    else
      heartbeat <= heartbeat + 8'b1;
  end

  assign uio_out = 8'b0;
  assign uio_oe  = 8'b0;          // safe state: all protocol pins high-Z
  assign uo_out  = heartbeat;

  wire _unused = &{ena, ui_in, uio_in, 1'b0};

endmodule
