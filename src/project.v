/*
 * PEX-16 protocol emulator -- top level.
 * Copyright (c) 2026 Vikas T, SreeHarsha MS
 * SPDX-License-Identifier: Apache-2.0
 *
 * A protocol here is a program, not a hardware block. The host loads a program
 * over SPI while the engine is halted, then starts it; the engine drives the
 * eight bidirectional pins with cycle-exact timing.
 *
 * Pin map
 *   uio[7:0]  protocol pins P0-P7, per-pin output enable (open-drain capable)
 *   ui[0]     host SCLK            ui[7:4]  protocol inputs P8-P11 (capture)
 *   ui[1]     host MOSI
 *   ui[2]     host CS_N
 *   ui[3]     RUN, external run request
 *   uo[0]     host MISO            uo[7:4]  mirror of uio[3:0] for a scope
 *   uo[1]     HALTED
 *   uo[2]     ERROR, sticky
 *   uo[3]     ACTIVE heartbeat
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

  wire h_sclk  = ui_in[0];
  wire h_mosi  = ui_in[1];
  wire h_cs_n  = ui_in[2];
  wire ext_run = ui_in[3];

  wire [8:0]  core_imem_addr, host_imem_addr;
  wire [15:0] host_imem_wdata, imem_rdata;
  wire        host_imem_we, host_imem_sel;

  wire        run_req, halt_req;
  wire [8:0]  start_pc;
  wire [1:0]  reg_sel;
  wire [15:0] reg_wdata;
  wire        reg_we;

  wire [15:0] host_tx_wdata, rx_rdata, tx_rdata, rx_wdata;
  wire        host_tx_push, host_rx_pop;
  wire        tx_empty, tx_full, rx_empty, rx_full, tx_pop, rx_push;

  wire [7:0]  pins, dirs;
  wire        halted, ovr, err_busy, miso;
  wire [3:0]  err;
  wire [5:0]  status;
  wire [15:0] t_out;

  // Single-ported memory. The host writes only while halted, so the engine is
  // never fetching at the same time and this mux cannot collide.
  wire [8:0] imem_addr = host_imem_sel ? host_imem_addr : core_imem_addr;

  pex_imem #(.DEPTH(128), .AW(9)) u_imem (
      .clk(clk), .addr(imem_addr), .wdata(host_imem_wdata),
      .we(host_imem_we), .rdata(imem_rdata)
  );

  pex_fifo u_txf (
      .clk(clk), .rst_n(rst_n),
      .wdata(host_tx_wdata), .push(host_tx_push),
      .rdata(tx_rdata), .pop(tx_pop),
      .empty(tx_empty), .full(tx_full), .count()
  );

  pex_fifo u_rxf (
      .clk(clk), .rst_n(rst_n),
      .wdata(rx_wdata), .push(rx_push),
      .rdata(rx_rdata), .pop(host_rx_pop),
      .empty(rx_empty), .full(rx_full), .count()
  );

  pex_core u_core (
      .clk(clk), .rst_n(rst_n),
      .run_req(run_req | ext_run), .halt_req(halt_req), .start_pc(start_pc),
      .imem_addr(core_imem_addr), .imem_rdata(imem_rdata),
      .host_reg_sel(reg_sel), .host_reg_wdata(reg_wdata), .host_reg_we(reg_we),
      .pin_in({ui_in[7:4], uio_in}), .pins(pins), .dirs(dirs),
      .tx_rdata(tx_rdata), .tx_empty(tx_empty), .tx_pop(tx_pop),
      .rx_wdata(rx_wdata), .rx_full(rx_full), .rx_push(rx_push),
      .halted(halted), .ovr(ovr), .err(err), .status(status), .t_out(t_out)
  );

  pex_host u_host (
      .clk(clk), .rst_n(rst_n),
      .sclk_pin(h_sclk), .mosi_pin(h_mosi), .cs_n_pin(h_cs_n), .miso(miso),
      .imem_addr(host_imem_addr), .imem_wdata(host_imem_wdata),
      .imem_we(host_imem_we), .imem_sel(host_imem_sel), .imem_rdata(imem_rdata),
      .run_req(run_req), .halt_req(halt_req), .start_pc(start_pc),
      .halted(halted),
      .reg_sel(reg_sel), .reg_wdata(reg_wdata), .reg_we(reg_we),
      .tx_wdata(host_tx_wdata), .tx_push(host_tx_push),
      .rx_rdata(rx_rdata), .rx_pop(host_rx_pop), .rx_empty(rx_empty),
      .status_in({t_out[5:0], status, err_busy, ovr, rx_empty, halted}),
      .err_busy(err_busy)
  );

  reg heartbeat;
  always @(posedge clk) begin
    if (!rst_n)       heartbeat <= 1'b0;
    else if (!halted) heartbeat <= ~heartbeat;
  end

  assign uio_out = pins;
  assign uio_oe  = dirs;
  assign uo_out  = {pins[3:0], heartbeat, (|err) | err_busy | ovr, halted, miso};

  wire _unused = &{ena, tx_full, t_out[15:6], err[3:1], 1'b0};

endmodule
