/*
 * Copyright (c) 2026 Rajat Gupta
 * SPDX-License-Identifier: Apache-2.0
 *
 * ledctl pixel engine: the light engine of the ledctl board, in silicon.
 *
 * The board's FPGA keeps the frame in its memory and hands the chip one byte whenever the chip asks
 * for it. The chip turns those bytes into a WS2812B strip signal with brightness correction and
 * temporal dithering (smooth fades from an 8-bit strip), and dims two plain light strings with PWM.
 * It needs no frame memory: the dither pattern comes from the refresh count, the LED number and the
 * colour, so the whole thing fits in one Tiny Tapeout tile.
 *
 * Byte interface (everything on clk, which the host drives at 25-30 MHz, 27 MHz nominal):
 *   uo[1] REQ   toggles for each byte the chip wants. The host puts the byte on ui[7:0] within 12 cycles
 *               and holds it until the next toggle; the chip samples ui 15 cycles after the toggle.
 *   uo[2] SOF   toggles at the start of each refresh: the host restarts its byte stream.
 *   (Toggles, not pulses: the host's clock edge and the chip's are a few ns apart across the socket, and a
 *   change can't be missed the way a one-cycle pulse can.)
 *   Stream per refresh: N (LED count, 0-255), STAR_A level, STAR_B level, then N x (G, R, B) in the
 *   strip's wire order. With gamma on, the pixel bytes are linear levels (0-255).
 *
 * Config (static inputs): uio[0] RUN (refresh continuously), uio[1] DITHER, uio[2] GAMMA.
 * Outputs: uo[0] strip data, uo[3] / uo[4] star PWM (~26 kHz, 8 bit), uo[5] toggles every refresh.
 */

`default_nettype none

module tt_um_silverajat_ledctl_pixel (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  // WS2812B timing at 27 MHz: 1.26 us bits, 0.41 us / 0.81 us high, 300 us reset gap
  localparam [5:0]  T_BIT = 6'd34, T_0H = 6'd11, T_1H = 6'd22;
  localparam [12:0] T_RES = 13'd8100;
  localparam [3:0]  LAT   = 4'd15;   // REQ -> sample delay

  wire run    = uio_in[0];
  wire dither = uio_in[1];
  wire gamma  = uio_in[2];

  // ------------------------------------------------------------------ byte fetch
  reg        fetch_go;               // ask for a byte (set by the sequencer below)
  reg        req;                    // REQ toggle out
  reg        fbusy;
  reg  [3:0] fd;
  reg        got;                    // one-cycle: inb holds a fresh byte
  reg  [7:0] inb;

  always @(posedge clk) begin
    if (!rst_n) begin
      req <= 1'b0; fbusy <= 1'b0; fd <= 4'd0; got <= 1'b0; inb <= 8'd0;
    end else begin
      got <= 1'b0;
      if (fetch_go) begin
        req <= ~req; fbusy <= 1'b1; fd <= 4'd0;
      end else if (fbusy) begin
        fd <= fd + 1'b1;
        if (fd == LAT - 1'b1) begin fbusy <= 1'b0; got <= 1'b1; inb <= ui_in; end
      end
    end
  end

  // ------------------------------------------------------------------ sequencer + strip output
  localparam [2:0] S_IDLE = 3'd0, S_HDR = 3'd1, S_FIRST = 3'd2, S_BITS = 3'd3, S_RES = 3'd4;
  reg  [2:0]  st;
  reg  [1:0]  hidx;                  // header byte index
  reg  [7:0]  n;                     // LEDs in this refresh
  reg  [7:0]  star_a, star_b;
  reg  [7:0]  fled;                  // LED / colour of the next pixel byte to be processed
  reg  [1:0]  fcol;
  reg         more;                  // pixel bytes still to fetch
  reg  [7:0]  sh;                    // byte being shifted out
  reg         sh_last;
  reg  [7:0]  nx;                    // next byte, ready to shift
  reg         nx_valid, nx_last;
  reg  [2:0]  bitn;
  reg  [12:0] cnt;                   // bit timing and reset gap
  reg  [7:0]  fcnt;                  // refresh counter (dither pattern)
  reg         ws, sof, ftog;

  // serial multiplier: g = v * (v + 2) = v^2 + 2v, the brightness curve (16 bits: 8 whole + 8 fraction)
  reg         mbusy, mdone;
  reg  [2:0]  mstep;
  reg  [16:0] p;                     // {partial product, multiplier}
  reg  [8:0]  m;                     // v + 2
  reg  [7:0]  raw;
  wire [9:0]  psum = {1'b0, p[16:8]} + (p[0] ? {1'b0, m} : 10'd0);

  // dithering: show the fraction over time, against a threshold that walks through all 256 values in a
  // well-spread (bit-reversed) order, offset per LED and colour so neighbours are out of step
  wire [15:0] g     = p[15:0];
  wire [7:0]  ph    = fcnt + {fled[6:0], 1'b0} + {fcol, 6'd0};
  wire [7:0]  thr   = {ph[0], ph[1], ph[2], ph[3], ph[4], ph[5], ph[6], ph[7]};
  wire        up    = dither && (g[7:0] > thr) && (g[15:8] != 8'hFF);
  wire [7:0]  corr  = (g < 16'd64) ? 8'd0 : g[15:8] + {7'd0, up};   // under 1/4 step: off (would blink)
  wire        lastb = (fled == n - 1'b1) && (fcol == 2'd2);

  always @(posedge clk) begin
    if (!rst_n) begin
      st <= S_IDLE; hidx <= 2'd0; n <= 8'd0; star_a <= 8'd0; star_b <= 8'd0;
      fled <= 8'd0; fcol <= 2'd0; more <= 1'b0; sh <= 8'd0; sh_last <= 1'b0;
      nx <= 8'd0; nx_valid <= 1'b0; nx_last <= 1'b0; bitn <= 3'd0; cnt <= 13'd0;
      fcnt <= 8'd0; ws <= 1'b0; sof <= 1'b0; ftog <= 1'b0; fetch_go <= 1'b0;
      mbusy <= 1'b0; mdone <= 1'b0; mstep <= 3'd0; p <= 17'd0; m <= 9'd0; raw <= 8'd0;
    end else begin
      fetch_go <= 1'b0;

      // a pixel byte arrived: start the brightness curve
      if (got && st != S_HDR) begin
        raw <= inb; p <= {9'd0, inb}; m <= {1'b0, inb} + 9'd2; mbusy <= 1'b1; mstep <= 3'd0;
      end else if (mbusy) begin
        p <= {psum, p[7:1]};
        mstep <= mstep + 1'b1;
        if (mstep == 3'd7) begin mbusy <= 1'b0; mdone <= 1'b1; end
      end

      // the curve is done: correct + dither, park it as the next byte to shift
      if (mdone && !nx_valid) begin
        nx <= gamma ? corr : raw;
        nx_valid <= 1'b1;
        nx_last <= lastb;
        mdone <= 1'b0;
        if (lastb) more <= 1'b0;
        if (fcol == 2'd2) begin fcol <= 2'd0; fled <= fled + 1'b1; end
        else fcol <= fcol + 1'b1;
      end

      case (st)
        S_IDLE: begin
          ws <= 1'b0;
          if (run) begin
            sof <= ~sof; hidx <= 2'd0; fled <= 8'd0; fcol <= 2'd0;
            nx_valid <= 1'b0; mdone <= 1'b0; fetch_go <= 1'b1; st <= S_HDR;
          end
        end
        S_HDR: if (got) begin
          case (hidx)
            2'd0: n <= inb;
            2'd1: star_a <= inb;
            default: star_b <= inb;
          endcase
          if (hidx == 2'd2) begin
            if (n == 8'd0) begin st <= S_RES; cnt <= 13'd0; end
            else begin more <= 1'b1; fetch_go <= 1'b1; st <= S_FIRST; end
          end else begin
            hidx <= hidx + 1'b1; fetch_go <= 1'b1;
          end
        end
        S_FIRST: if (nx_valid) begin
          sh <= nx; sh_last <= nx_last; nx_valid <= 1'b0;
          if (more && !nx_last) fetch_go <= 1'b1;
          bitn <= 3'd0; cnt <= 13'd0; st <= S_BITS;
        end
        S_BITS: begin
          ws <= (cnt[5:0] < (sh[7] ? T_1H : T_0H));
          if (cnt[5:0] == T_BIT - 1'b1) begin
            cnt <= 13'd0;
            sh <= {sh[6:0], 1'b0};
            bitn <= bitn + 1'b1;
            if (bitn == 3'd7) begin
              if (sh_last) begin st <= S_RES; ws <= 1'b0; end
              else if (nx_valid) begin
                sh <= nx; sh_last <= nx_last; nx_valid <= 1'b0;
                if (more && !nx_last) fetch_go <= 1'b1;
              end else begin st <= S_RES; ws <= 1'b0; end      // host too slow: end this refresh
            end
          end else cnt <= cnt + 1'b1;
        end
        S_RES: begin
          ws <= 1'b0;
          if (cnt == T_RES) begin
            st <= S_IDLE; fcnt <= fcnt + 1'b1; ftog <= ~ftog;
          end else cnt <= cnt + 1'b1;
        end
        default: st <= S_IDLE;
      endcase
    end
  end

  // ------------------------------------------------------------------ star PWM (~26 kHz at 27 MHz)
  // set/reset flops with equality compares: on at the start of each period, off at the level
  reg  [9:0] pc;
  reg        pa, pb;
  wire [7:0] pcnt = pc[9:2];
  always @(posedge clk) begin
    if (!rst_n) begin
      pc <= 10'd0; pa <= 1'b0; pb <= 1'b0;
    end else begin
      pc <= pc + 1'b1;
      if (pcnt == 8'd0) begin pa <= (star_a != 8'd0); pb <= (star_b != 8'd0); end
      else begin
        if (pcnt == star_a) pa <= 1'b0;
        if (pcnt == star_b) pb <= 1'b0;
      end
    end
  end

  assign uo_out  = {2'b00, ftog, run & pb, run & pa, sof, req, ws};
  assign uio_out = 8'd0;
  assign uio_oe  = 8'd0;

  wire _unused = &{ena, uio_in[7:3], 1'b0};

endmodule
