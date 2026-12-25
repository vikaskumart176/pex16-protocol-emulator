/*
 * PEX-16 execution engine.
 * Copyright (c) 2026 Vikas T
 * SPDX-License-Identifier: Apache-2.0
 *
 * One 16-bit instruction retires per clock, plus 0-7 idle cycles from the
 * per-instruction delay field. Timing contract, matched cycle for cycle by
 * tools/pexmodel.py:
 *
 *   - DLY idles AFTER the effect, so outputs hold their new value through it.
 *   - While stalled, T keeps counting, outputs hold, inputs keep being sampled.
 *   - WAITT does DEADLINE += PERIOD, never T + PERIOD, so a body that runs long
 *     cannot shift the following bit edges.
 *   - If T has already passed DEADLINE, WAITT falls through and sets OVR.
 *
 * The instruction memory has a registered read, so imem_addr is driven with the
 * NEXT pc: the word for pc_k was requested in cycle k-1 and is on imem_rdata now.
 */

`default_nettype none

module pex_core (
    input  wire        clk,
    input  wire        rst_n,

    input  wire        run_req,
    input  wire        halt_req,
    input  wire [8:0]  start_pc,

    output wire [8:0]  imem_addr,
    input  wire [15:0] imem_rdata,

    input  wire [1:0]  host_reg_sel,
    input  wire [15:0] host_reg_wdata,
    input  wire        host_reg_we,

    input  wire [11:0] pin_in,
    output reg  [7:0]  pins,
    output reg  [7:0]  dirs,

    input  wire [15:0] tx_rdata,
    input  wire        tx_empty,
    output wire        tx_pop,
    output wire [15:0] rx_wdata,
    input  wire        rx_full,
    output wire        rx_push,

    output reg         halted,
    output reg         ovr,
    output reg  [3:0]  err,
    output reg  [5:0]  status,
    output wire [15:0] t_out
);

`include "pex_isa.vh"

  reg [8:0]  pc;
  reg [15:0] x, y;
  reg [15:0] osr, isr;
  reg [4:0]  osr_cnt, isr_cnt;
  reg [15:0] t, deadline, period;
  reg [5:0]  cfg;
  reg        zf, cf;
  reg [2:0]  dly_left;
  reg        priming;

  reg [11:0] sync0, sync1;

  wire [2:0] cfg_pinsel   = cfg[PEX_CFG_PINSEL_HI:PEX_CFG_PINSEL_LO];
  wire       cfg_side_en  = cfg[PEX_CFG_SIDE_EN];
  wire       cfg_side_tgt = cfg[PEX_CFG_SIDE_TGT];
  wire       cfg_shift_l  = cfg[PEX_CFG_SHIFT_DIR];

  wire [15:0] insn   = imem_rdata;
  wire [2:0]  op     = insn[15:13];
  wire [9:0]  operand = insn[9:0];
  wire [2:0]  dly    = cfg_side_en ? {1'b0, insn[12:11]} : insn[12:10];
  wire        side   = insn[10];

  // What each pin reads back: our driven value where we drive, else the pad.
  wire [7:0]  pin_rd = (pins & dirs) | (pin_in[7:0] & ~dirs);
  wire [11:0] pin_sync = sync1;

  // --- operand slices -------------------------------------------------
  wire [1:0] f_dest2 = operand[9:8];
  wire [7:0] f_imm8  = operand[7:0];
  wire [4:0] f_cnt   = operand[4:0];
  wire [1:0] f_wmode = operand[9:8];
  wire       f_wpol  = operand[7];
  wire [2:0] f_wpin  = operand[2:0];
  wire [2:0] f_cond  = operand[9:7];
  wire [6:0] f_off   = operand[6:0];
  wire [2:0] f_mdst  = operand[9:7];
  wire [2:0] f_msrc  = operand[6:4];
  wire [1:0] f_tr    = operand[3:2];
  wire [2:0] f_afunc = operand[9:7];
  wire       f_adst  = operand[6];
  wire       f_asrc  = operand[5];
  wire [4:0] f_aimm  = operand[4:0];
  wire       f_jabs  = operand[9];
  wire [8:0] f_jtgt  = operand[8:0];
  wire [2:0] f_sub   = operand[8:6];
  wire [5:0] f_simm  = operand[5:0];

  wire [4:0] shift_n = f_cnt + 5'd1;

  // --- register read port ---------------------------------------------
  function [15:0] reg_rd(input [2:0] sel);
    case (sel)
      PEX_REG_PINS: reg_rd = {8'b0, pins};
      PEX_REG_DIRS: reg_rd = {8'b0, dirs};
      PEX_REG_X:    reg_rd = x;
      PEX_REG_Y:    reg_rd = y;
      PEX_REG_OSR:  reg_rd = osr;
      PEX_REG_ISR:  reg_rd = isr;
      PEX_REG_T:    reg_rd = t;
      default:      reg_rd = 16'b0;
    endcase
  endfunction

  function [15:0] bitrev(input [15:0] v);
    integer i;
    begin
      for (i = 0; i < 16; i = i + 1)
        bitrev[i] = v[15-i];
    end
  endfunction

  // --- ALU --------------------------------------------------------------
  wire [15:0] alu_a = f_adst ? y : x;
  wire [15:0] alu_b = f_asrc ? (f_aimm[0] ? y : x) : {11'b0, f_aimm};
  reg  [16:0] alu_r;
  always @* begin
    case (f_afunc)
      PEX_ALU_ADD: alu_r = alu_a + alu_b;
      PEX_ALU_SUB: alu_r = alu_a - alu_b;
      PEX_ALU_CMP: alu_r = alu_a - alu_b;
      PEX_ALU_AND: alu_r = {1'b0, alu_a & alu_b};
      PEX_ALU_OR:  alu_r = {1'b0, alu_a | alu_b};
      PEX_ALU_XOR: alu_r = {1'b0, alu_a ^ alu_b};
      PEX_ALU_SHL: alu_r = {1'b0, alu_a << alu_b[3:0]};
      default:     alu_r = {1'b0, alu_a >> alu_b[3:0]};
    endcase
  end

  // --- branch conditions -------------------------------------------------
  reg cond_met;
  always @* begin
    case (f_cond)
      PEX_COND_ALWAYS: cond_met = 1'b1;
      PEX_COND_XZ:     cond_met = (x == 16'b0);
      PEX_COND_XNZ:    cond_met = (x != 16'b0);
      PEX_COND_YZ:     cond_met = (y == 16'b0);
      PEX_COND_YNZ:    cond_met = (y != 16'b0);
      PEX_COND_PIN:    cond_met = pin_sync[cfg_pinsel];
      PEX_COND_OSRNE:  cond_met = (osr_cnt != 5'b0);
      default:         cond_met = zf;
    endcase
  end

  // --- stall detection ----------------------------------------------------
  wire is_wait  = (op == PEX_OP_WAIT);
  wire is_waitt = is_wait && (f_wmode == PEX_WM_TIME);
  wire is_wpin  = is_wait && (f_wmode == PEX_WM_PIN);
  wire is_sys   = (op == PEX_OP_SYS) && !f_jabs;

  // 16-bit wrap-aware "t has not yet reached deadline"
  wire [15:0] to_go = deadline - t;
  wire        before_deadline = (to_go != 16'b0) && !to_go[15];

  wire stall_waitt = is_waitt && (period != 16'b0) && before_deadline;
  wire stall_wpin  = is_wpin  && (pin_sync[f_wpin] != f_wpol);
  wire stall_push  = is_sys && (f_sub == PEX_SYS_PUSH) && rx_full;
  wire stall_pull  = is_sys && (f_sub == PEX_SYS_PULL) && tx_empty;
  wire stalled     = stall_waitt | stall_wpin | stall_push | stall_pull;

  wire executing = !halted && !priming && (dly_left == 3'b0) && !stalled;

  // --- next pc -------------------------------------------------------------
  wire [8:0] pc_inc  = pc + 9'd1;
  wire [8:0] pc_br   = pc_inc + {{2{f_off[6]}}, f_off};
  reg  [8:0] pc_next;
  always @* begin
    if (!executing)
      pc_next = pc;
    else if (op == PEX_OP_JMP)
      pc_next = cond_met ? pc_br : pc_inc;
    else if ((op == PEX_OP_SYS) && f_jabs)
      pc_next = f_jtgt;
    else
      pc_next = pc_inc;
  end

  // Address the memory a cycle early: the word for pc_k was asked for in k-1.
  assign imem_addr = priming ? start_pc : pc_next;
  assign t_out     = t;
  assign rx_wdata  = isr;

  // Combinational, so the FIFO advances on the same edge the instruction retires.
  assign tx_pop  = executing && is_sys && (f_sub == PEX_SYS_PULL);
  assign rx_push = executing && is_sys && (f_sub == PEX_SYS_PUSH);

  // --- shift results --------------------------------------------------------
  wire [16:0] shift_mask17 = (17'd1 << shift_n) - 17'd1;
  wire [15:0] shift_mask   = shift_mask17[15:0];
  wire [15:0] osr_bits = cfg_shift_l ? (osr >> (16 - shift_n)) : (osr & shift_mask);
  wire [15:0] osr_next = cfg_shift_l ? (osr << shift_n) : (osr >> shift_n);
  wire [15:0] in_src   = (f_dest2 == PEX_DEST_PINS) ? {4'b0, pin_sync[7:0]}
                                                    : reg_rd({1'b0, f_dest2});
  wire [15:0] in_bits  = in_src & shift_mask;
  wire [15:0] isr_next = cfg_shift_l ? ((isr << shift_n) | in_bits)
                                     : ((isr >> shift_n) | (in_bits << (16 - shift_n)));

  wire [15:0] mov_src  = reg_rd(f_msrc);
  wire [15:0] mov_val  = (f_tr == PEX_TR_INV) ? ~mov_src
                       : (f_tr == PEX_TR_REV) ? bitrev(mov_src)
                       : mov_src;

  wire [7:0] side_mask = 8'b1 << cfg_pinsel;

  always @(posedge clk) begin
    sync0 <= {pin_in[11:8], pin_rd};
    sync1 <= sync0;

    if (!rst_n) begin
      pc       <= 9'b0;
      x        <= 16'b0;
      y        <= 16'b0;
      osr      <= 16'b0;
      isr      <= 16'b0;
      osr_cnt  <= 5'b0;
      isr_cnt  <= 5'b0;
      t        <= 16'b0;
      deadline <= 16'b0;
      period   <= 16'b0;
      pins     <= 8'b0;
      dirs     <= 8'b0;          // safe state: every protocol pin high-Z
      cfg      <= 6'b0;
      zf       <= 1'b0;
      cf       <= 1'b0;
      dly_left <= 3'b0;
      halted   <= 1'b1;
      priming  <= 1'b0;
      ovr      <= 1'b0;
      err      <= 4'b0;
      status   <= 6'b0;
    end else begin
      if (host_reg_we && halted) begin
        case (host_reg_sel)
          2'd0: period <= host_reg_wdata;
          2'd1: cfg    <= host_reg_wdata[5:0];
          2'd2: x      <= host_reg_wdata;
          default: y   <= host_reg_wdata;
        endcase
      end

      if (halt_req) begin
        halted  <= 1'b1;
        priming <= 1'b0;
        dirs    <= 8'b0;
      end else if (run_req && halted) begin
        halted   <= 1'b0;
        priming  <= 1'b1;
        pc       <= start_pc;
        ovr      <= 1'b0;
        dly_left <= 3'b0;
      end else if (!halted) begin
        t <= t + 16'd1;

        if (priming) begin
          priming <= 1'b0;
        end else if (dly_left != 3'b0) begin
          dly_left <= dly_left - 3'd1;
        end else if (!stalled) begin
          pc       <= pc_next;
          dly_left <= dly;

          case (op)
            PEX_OP_SET: begin
              case (f_dest2)
                PEX_DEST_PINS: pins <= f_imm8;
                PEX_DEST_DIRS: dirs <= f_imm8;
                PEX_DEST_X:    x    <= {8'b0, f_imm8};
                default:       y    <= {8'b0, f_imm8};
              endcase
            end

            PEX_OP_WAIT: begin
              if (is_waitt) begin
                if (period == 16'b0) begin
                  err[1] <= 1'b1;
                end else begin
                  if (!before_deadline && (t != deadline))
                    ovr <= 1'b1;
                  deadline <= deadline + period;
                end
              end
            end

            PEX_OP_OUT: begin
              osr     <= osr_next;
              osr_cnt <= (osr_cnt > shift_n) ? (osr_cnt - shift_n) : 5'b0;
              case (f_dest2)
                PEX_DEST_PINS:
                  pins <= (pins & ~shift_mask[7:0]) | (osr_bits[7:0] & shift_mask[7:0]);
                PEX_DEST_DIRS:
                  dirs <= (dirs & ~shift_mask[7:0]) | (osr_bits[7:0] & shift_mask[7:0]);
                PEX_DEST_X: x <= osr_bits;
                default:    y <= osr_bits;
              endcase
            end

            PEX_OP_IN: begin
              isr     <= isr_next;
              isr_cnt <= (({1'b0, isr_cnt} + {1'b0, shift_n}) > 6'd16)
                           ? 5'd16 : (isr_cnt + shift_n);
            end

            PEX_OP_JMP: begin
              if (cond_met) begin
                if (f_cond == PEX_COND_XNZ) x <= x - 16'd1;
                if (f_cond == PEX_COND_YNZ) y <= y - 16'd1;
              end
            end

            PEX_OP_MOV: begin
              case (f_mdst)
                PEX_REG_PINS: pins <= mov_val[7:0];
                PEX_REG_DIRS: dirs <= mov_val[7:0];
                PEX_REG_X:    x    <= mov_val;
                PEX_REG_Y:    y    <= mov_val;
                PEX_REG_OSR:  osr  <= mov_val;
                PEX_REG_ISR:  isr  <= mov_val;
                default:      ;
              endcase
            end

            PEX_OP_ALU: begin
              zf <= (alu_r[15:0] == 16'b0);
              cf <= alu_r[16];
              if (f_afunc != PEX_ALU_CMP) begin
                if (f_adst) y <= alu_r[15:0];
                else        x <= alu_r[15:0];
              end
            end

            PEX_OP_SYS: begin
              if (!f_jabs) begin
                case (f_sub)
                  PEX_SYS_PUSH: begin
                    isr     <= 16'b0;
                    isr_cnt <= 5'b0;
                  end
                  PEX_SYS_PULL: begin
                    osr     <= tx_rdata;
                    osr_cnt <= 5'd16;
                  end
                  PEX_SYS_SETPER: begin
                    period <= x;
                    if (x == 16'b0) err[1] <= 1'b1;
                  end
                  PEX_SYS_SYNC: begin
                    deadline <= t + period;
                    ovr      <= 1'b0;
                  end
                  PEX_SYS_SETCFG: cfg    <= f_simm;
                  PEX_SYS_STATUS: status <= f_simm;
                  PEX_SYS_HALT: begin
                    halted <= 1'b1;
                    dirs   <= 8'b0;
                  end
                  default: ;
                endcase
              end
            end

            default: ;
          endcase

          // side-set rides on top of whatever the instruction just wrote
          if (cfg_side_en) begin
            if (cfg_side_tgt)
              dirs <= side ? (dirs | side_mask) : (dirs & ~side_mask);
            else
              pins <= side ? (pins | side_mask) : (pins & ~side_mask);
          end
        end
      end
    end
  end

endmodule
