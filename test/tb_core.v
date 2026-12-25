/*
 * Copyright (c) 2026 Vikas T, SreeHarsha MS
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none
`timescale 1ns / 1ps

/* Unit testbench for the engine: core + imem + FIFOs, with a backdoor so the
   cocotb test can load a program and preset PERIOD before the host interface
   exists. */
module tb_core ();

  initial begin
    $dumpfile("tb_core.fst");
    $dumpvars(0, tb_core);
    #1;
  end

  reg         clk = 0;
  reg         rst_n = 0;
  reg         run_req = 0;
  reg         halt_req = 0;
  reg  [8:0]  start_pc = 0;
  reg  [11:0] pin_in = 0;

  wire [8:0]  imem_addr;
  wire [15:0] imem_rdata;
  reg  [8:0]  ld_addr = 0;
  reg  [15:0] ld_data = 0;
  reg         ld_we = 0;

  wire [7:0]  pins, dirs;
  wire        halted, ovr;
  wire [3:0]  err;
  wire [5:0]  status;
  wire [15:0] t_out;

  wire [15:0] tx_rdata, rx_wdata;
  wire        tx_empty, tx_full, rx_empty, rx_full, tx_pop, rx_push;
  reg  [15:0] tx_wdata = 0;
  reg         tx_push = 0;
  reg         rx_pop = 0;

  pex_imem #(.DEPTH(64), .AW(9)) imem (
      .clk   (clk),
      .addr  (ld_we ? ld_addr : imem_addr),
      .wdata (ld_data),
      .we    (ld_we),
      .rdata (imem_rdata)
  );

  pex_fifo txf (
      .clk(clk), .rst_n(rst_n),
      .wdata(tx_wdata), .push(tx_push),
      .rdata(tx_rdata), .pop(tx_pop),
      .empty(tx_empty), .full(tx_full), .count()
  );

  pex_fifo rxf (
      .clk(clk), .rst_n(rst_n),
      .wdata(rx_wdata), .push(rx_push),
      .rdata(), .pop(rx_pop),
      .empty(rx_empty), .full(rx_full), .count()
  );

  pex_core core (
      .clk(clk), .rst_n(rst_n),
      .run_req(run_req), .halt_req(halt_req), .start_pc(start_pc),
      .imem_addr(imem_addr), .imem_rdata(imem_rdata),
      .host_reg_sel(2'b0), .host_reg_wdata(16'b0), .host_reg_we(1'b0),
      .pin_in(pin_in), .pins(pins), .dirs(dirs),
      .tx_rdata(tx_rdata), .tx_empty(tx_empty), .tx_pop(tx_pop),
      .rx_wdata(rx_wdata), .rx_full(rx_full), .rx_push(rx_push),
      .halted(halted), .ovr(ovr), .err(err), .status(status), .t_out(t_out)
  );

endmodule
