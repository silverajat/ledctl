// ledctl v1 FPGA: music-sync LED controller (GW2AR-LV18QN88C8/I7, 27 MHz)
//
//  ESP32 --UART 115200--> cmd parser --> base colour (r,g,b), mode
//  ICS-43434 --I2S--> 24-bit samples (~26.4 kHz) --> beat detector (M1 model, fixed point)
//  mode 0 STATIC : strip = base colour
//  mode 1 MUSIC  : strip = base colour x (floor + loudness + beat flash)
//  mode 2 CHILL  : strip = base colour x (floor + slow loudness), no flash
//  telemetry --> ESP32 every 10 ms + on beats: 0xFF, loud, level, beat count
//  LED0 = beat indicator, LED1 = heartbeat
//
//  UART frame (ESP32 -> FPGA): 0xA5, cmd, a, b, c
//     cmd 'C' : base colour r=a g=b b=c (0-255, ESP32 applies the power cap)
//     cmd 'M' : mode = a
//     cmd 'T' : beat threshold ratio in 1/8 steps = a (16 = 2.0x), floor = b
module ledctl_top (
    input  wire clk,        // pin 4, 27 MHz
    input  wire uart_rx,    // pin 70, from ESP32 GPIO4
    output wire uart_tx,    // pin 69, to ESP32 GPIO5
    output wire i2s_sck,    // pin 82
    output wire i2s_ws,     // pin 81
    input  wire i2s_sd,     // pin 80
    output wire pwm_r,      // pin 71
    output wire pwm_g,      // pin 72
    output wire pwm_b,      // pin 73
    output wire led0_n,     // pin 74
    output wire led1_n,     // pin 75
    output wire ws_direct,  // pin 48 = J3 pin 3: WS2812B data straight from the FPGA (3.3 V, no resistor needed)
    // Tiny Tapeout socket (J6/J7): the chip carrier
    output wire tt_clk,          // pin 25
    output wire tt_rst_n,        // pin 26
    output wire [7:0] tt_ui,     // pins 34..27 (ui0..ui7)
    input  wire [7:0] tt_uo,     // pins 11,13,15,16,17,18,19,20 (uo0..uo7)
    output wire [7:0] tt_uio,    // pins 42..35 (uio0..uio7): config into the chip
    output wire tt_ena,          // pin 76: ctrl_ena (project mux)
    output wire tt_sel_inc,      // pin 77: ctrl_sel_inc
    output wire tt_sel_rst_n     // pin 10: ctrl_sel_rst_n
);
    // ---------------- reset ----------------
    reg [7:0] por = 0;
    wire rst = ~por[7];
    always @(posedge clk) if (!por[7]) por <= por + 1'b1;

    // ---------------- UART RX + command parser ----------------
    wire [7:0] rx_byte; wire rx_valid;
    uart_rx #(.DIV(27)) u_rx (.clk(clk), .rx(uart_rx), .data(rx_byte), .valid(rx_valid)); // 27e6 / 1e6 = 27 -> 1 Mbaud exactly

    reg [7:0] base_r = 8'd40, base_g = 8'd10, base_b = 8'd60;
    reg [1:0] mode = 2'd1;
    reg [7:0] thr_ratio = 8'd16, thr_floor = 8'd8;
    reg [2:0] fstate = 0; reg [7:0] fcmd, fa, fb;
    // addressable strip settings
    reg [8:0] nleds = 9'd60;          // LEDs on the strip (max 300)
    reg ws_mode = 1'b1;               // 1 = WS2812B data out, 0 = old analog RGB PWM on J4
    // extra lights on J4's spare MOSFET outputs while the strip runs on its data pin (e.g. a star string):
    // "S" g b sets their brightness 0-255 (G = J4 pin 2, B = J4 pin 4); off when the laptop's frames stop
    reg [7:0] star_g = 8'd0, star_b = 8'd0;
    reg dither = 1'b0;          // 1: frames hold linear levels; brightness correction + temporal dithering here
    reg [1:0] engine = 2'd0;    // light engine: 0 this FPGA, 1 the chip design emulated in this FPGA, 2 the real chip
    reg [9:0] tt_addr = 10'd0;  // the chip's project number on the Tiny Tapeout mux
    // frame packets: 0xA7, n_lo, n_hi, then n * (R, G, B). Two banks: one being shown, one being filled.
    reg [7:0] fb_mem [0:2047];        // bank 0 = 0..1023, bank 1 = 1024..2047
    reg wbank = 1'b0, sbank = 1'b1;   // write bank, show bank
    reg [10:0] wptr = 0; reg [9:0] wleft = 0; reg [8:0] fn = 0;
    reg frame_done = 1'b0;
    reg [7:0] rx_cmds = 0;            // packets received (diagnostics, sent in the telemetry)
    reg [15:0] gap = 0;               // bytes of a packet must keep coming: >1 ms gap = resync
    always @(posedge clk) begin
        frame_done <= 1'b0;
        if (rx_valid) gap <= 0; else if (gap != 16'hFFFF) gap <= gap + 1'b1;
        if (rst) fstate <= 0;
        else if (fstate >= 3'd5 && gap > 16'd27000 && !rx_valid) fstate <= 0;
        else if (rx_valid) begin
            case (fstate)
                0: if (rx_byte == 8'hA5) fstate <= 1; else if (rx_byte == 8'hA7) fstate <= 5;
                5: begin fn[7:0] <= rx_byte; fstate <= 6; end
                6: begin
                    fn[8] <= rx_byte[0];
                    wleft <= ({rx_byte[0], fn[7:0]} > 9'd300 ? 10'd900 : {rx_byte[0], fn[7:0]} * 2'd3);
                    wptr <= {wbank, 10'd0};
                    fstate <= ({rx_byte[0], fn[7:0]} == 0) ? 3'd0 : 3'd7;
                end
                7: begin
                    fb_mem[wptr] <= rx_byte;
                    wptr <= wptr + 1'b1;
                    wleft <= wleft - 1'b1;
                    if (wleft == 10'd1) begin
                        fstate <= 0;
                        sbank <= wbank; wbank <= ~wbank;     // show the new frame
                        frame_done <= 1'b1;
                        rx_cmds <= (rx_cmds == 8'd253) ? 8'd0 : rx_cmds + 1'b1;
                    end
                end
                1: begin fcmd <= rx_byte; fstate <= 2; end
                2: begin fa <= rx_byte; fstate <= 3; end
                3: begin fb <= rx_byte; fstate <= 4; end
                4: begin
                    fstate <= 0;
                    rx_cmds <= (rx_cmds == 8'd253) ? 8'd0 : rx_cmds + 1'b1;
                    case (fcmd)
                        "C": begin base_r <= fa; base_g <= fb; base_b <= rx_byte; end
                        "M": mode <= fa[1:0];
                        "T": begin thr_ratio <= fa; thr_floor <= fb; end
                        "N": nleds <= ({fb[0], fa} > 9'd300) ? 9'd300 : ({fb[0], fa} == 0 ? 9'd1 : {fb[0], fa});
                        "A": ws_mode <= fa[0];
                        "S": begin star_g <= fa; star_b <= fb; end
                        "D": dither <= fa[0];
                        "K": begin engine <= fa[1:0]; tt_addr <= {rx_byte[1:0], fb}; end
                        // "W" (bit timing) is accepted and ignored: the timing is fixed in the ws2812 module
                        default: ;
                    endcase
                end
                default: fstate <= 0;
            endcase
        end
    end

    // ---------------- I2S mic ----------------
    wire signed [23:0] sample; wire sample_valid;
    i2s_rx u_i2s (.clk(clk), .rst(rst), .sck(i2s_sck), .ws(i2s_ws), .sd(i2s_sd), .sample(sample), .valid(sample_valid));

    // ---------------- beat detector ----------------
    wire beat; wire [7:0] loud, loud_slow, level;
    beat_detect u_bd (.clk(clk), .rst(rst), .x(sample), .x_valid(sample_valid),
                      .ratio8(thr_ratio), .floor_in(thr_floor), .beat(beat), .loud(loud), .loud_slow(loud_slow),
                      .level(level));

    // ---------------- 3-band spectrum (bass / mid / high) ----------------
    wire [7:0] lv_bass, lv_mid, lv_high;
    bands u_bands (.clk(clk), .rst(rst), .x(sample), .x_valid(sample_valid),
                   .bass(lv_bass), .mid(lv_mid), .high(lv_high));

    // ---------------- 1 kHz tick ----------------
    reg [14:0] ms_cnt = 0; wire ms_tick = (ms_cnt == 15'd26999);
    always @(posedge clk) ms_cnt <= ms_tick ? 15'd0 : ms_cnt + 1'b1;

    // smoothed loudness for chill mode (~256 ms)
    reg [15:0] lsm = 0;
    always @(posedge clk) if (ms_tick) lsm <= lsm + loud - (lsm >> 8);

    // beat flash: jumps to 255, decays ~ 1/32 per 8 ms (~ 250 ms to fade)
    reg [7:0] flash = 0; reg [2:0] ms8 = 0;
    always @(posedge clk) begin
        if (beat && mode == 2'd1) flash <= 8'd255;
        else if (ms_tick) begin
            ms8 <= ms8 + 1'b1;
            if (ms8 == 0) flash <= flash - (flash >> 3) - (flash != 0);
        end
    end

    // intensity 0..255
    reg [9:0] inten;
    always @(posedge clk) begin
        case (mode)
            2'd0: inten <= 10'd255;
            2'd1: inten <= 10'd38 + (loud >> 1) + (flash >> 1) + (flash >> 2);
            2'd2: inten <= 10'd40 + lsm[15:8];
            default: inten <= 10'd0;      // mode 3 = off
        endcase
    end
    wire [7:0] k = (inten > 10'd255) ? 8'd255 : inten[7:0];

    // scaled colour = base * k / 256 (k=255 ~ full)
    reg [7:0] out_r, out_g, out_b;
    always @(posedge clk) begin
        out_r <= ({8'd0, base_r} * {8'd0, k}) >> 8;
        out_g <= ({8'd0, base_g} * {8'd0, k}) >> 8;
        out_b <= ({8'd0, base_b} * {8'd0, k}) >> 8;
    end

    // ---------------- PWM ~26 kHz (27 MHz / 4 / 256) ----------------
    reg [1:0] pdiv = 0; reg [7:0] pcnt = 0;
    always @(posedge clk) begin pdiv <= pdiv + 1'b1; if (pdiv == 0) pcnt <= pcnt + 1'b1; end
    wire a_r = (pcnt < out_r), a_g = (pcnt < out_g), a_b = (pcnt < out_b);

    // ---------------- WS2812B strip driver ----------------
    // Frames from the laptop (via the ESP32) are shown as they arrive. With no frames for 1 s, the whole strip
    // shows the old single colour (so the ESP32's own modes still work on the new strip).
    reg [9:0] since_frame = 10'd1000;     // ms since the last frame
    always @(posedge clk) begin
        if (frame_done) since_frame <= 0;
        else if (ms_tick && since_frame != 10'd1000) since_frame <= since_frame + 1'b1;
    end
    // "frames are arriving": a flag set by each frame and cleared 1 s after the last one (equality compare only)
    reg live_r = 1'b0;
    always @(posedge clk)
        if (frame_done) live_r <= 1'b1;
        else if (ms_tick && since_frame == 10'd999) live_r <= 1'b0;
    wire live = live_r;
    reg [4:0] ref_ms = 0;                  // refresh the uniform colour every 20 ms
    always @(posedge clk) if (ms_tick) ref_ms <= (ref_ms == 5'd19) ? 5'd0 : ref_ms + 1'b1;
    wire refresh = frame_done || (!live && ms_tick && ref_ms == 0);
    wire ws_out; wire [7:0] ws_frames;
    wire [10:0] fb_raddr; reg [7:0] fb_rdata;
    wire [10:0] ws_raddr;
    wire fpga_engine = (engine == 2'd0);
    ws2812 u_ws (.clk(clk), .start(refresh && ws_mode && fpga_engine), .n(nleds), .live(live && fpga_engine), .bank(sbank),
                 .dither(dither), .ur(out_r), .ug(out_g), .ub(out_b), .rd_addr(ws_raddr), .rd_data(fb_rdata),
                 .dout(ws_out), .frames(ws_frames));
    always @(posedge clk) fb_rdata <= fb_mem[fb_raddr];

    // ---------------- the pixel-engine chip (Tiny Tapeout), real or emulated ----------------
    // The chip asks for bytes (REQ toggles) and restarts its stream at each refresh (SOF toggles); this side
    // serves N, the two star levels, then the frame in the strip's wire order (G, R, B) from the frame buffer.
    wire chip_on  = !fpga_engine;
    wire [7:0] chip_cfg = {5'd0, dither, dither, live && ws_mode};     // GAMMA, DITHER, RUN
    reg  [7:0] cbyte = 8'd0;                                               // byte served to the chip
    // emulated: the very same Verilog that goes onto the chip
    wire [7:0] emu_uo, emu_uio_out, emu_uio_oe;
    tt_um_silverajat_ledctl_pixel u_chip (.ui_in(cbyte), .uo_out(emu_uo), .uio_in(chip_cfg), .uio_out(emu_uio_out),
                                          .uio_oe(emu_uio_oe), .ena(1'b1), .clk(clk), .rst_n(engine == 2'd1));
    // the real chip: outputs come back across the socket, so sync REQ / SOF before using them
    reg [7:0] uo_s1 = 0, uo_s2 = 0;
    always @(posedge clk) begin uo_s1 <= tt_uo; uo_s2 <= uo_s1; end
    wire [7:0] chip_uo = (engine == 2'd2) ? uo_s2 : emu_uo;
    reg  req_d = 0, sof_d = 0, rd_wait = 0, rd_wait2 = 0;
    reg  [9:0] sidx = 0;                 // byte index in this refresh's stream
    reg  [8:0] pled = 0; reg [1:0] pcol = 0; reg pbank = 0;
    reg  [10:0] srv_addr = 0;
    wire [1:0] pmcol = (pcol == 2'd0) ? 2'd1 : (pcol == 2'd1) ? 2'd0 : 2'd2;   // memory R,G,B -> wire G,R,B
    always @(posedge clk) begin
        req_d <= chip_uo[1]; sof_d <= chip_uo[2];
        rd_wait2 <= rd_wait; rd_wait <= 1'b0;
        if (rd_wait2) cbyte <= fb_rdata;
        if (chip_uo[2] != sof_d) begin sidx <= 0; pled <= 0; pcol <= 0; pbank <= sbank; end
        else if (chip_uo[1] != req_d) begin
            sidx <= sidx + 1'b1;
            case (sidx)
                10'd0: cbyte <= (nleds > 9'd255) ? 8'd255 : nleds[7:0];
                10'd1: cbyte <= star_g;
                10'd2: cbyte <= star_b;
                default: begin
                    srv_addr <= {pbank, 10'd0} + pled * 2'd3 + pmcol;
                    rd_wait <= 1'b1;
                    if (pcol == 2'd2) begin pcol <= 2'd0; pled <= pled + 1'b1; end else pcol <= pcol + 1'b1;
                end
            endcase
        end
    end
    assign fb_raddr = chip_on ? srv_addr : ws_raddr;
    // the real chip: clock (forwarded with an output DDR), reset, bytes, config, and the project mux
    ODDR u_ttclk (.D0(engine == 2'd2), .D1(1'b0), .TX(1'b0), .CLK(clk), .Q0(tt_clk), .Q1());
    // select project tt_addr: ena low, pulse sel_rst_n, pulse sel_inc tt_addr times, ena high, release reset
    reg [2:0] tsel = 0; reg [9:0] tcount = 0; reg [5:0] tdiv = 0;
    reg t_ena = 0, t_inc = 0, t_srst = 1, t_rst = 0;
    reg [1:0] engine_d = 0;
    always @(posedge clk) begin
        engine_d <= engine;
        tdiv <= tdiv + 1'b1;                                  // ~2.4 us steps
        if (engine != engine_d) begin tsel <= 3'd1; t_ena <= 0; t_rst <= 0; t_inc <= 0; t_srst <= 1; tcount <= 0; end
        else if (engine == 2'd2 && tdiv == 0) begin
            case (tsel)
                3'd1: begin t_srst <= 0; tsel <= 3'd2; end
                3'd2: begin t_srst <= 1; tsel <= 3'd3; end
                3'd3: if (tcount == tt_addr) tsel <= 3'd5; else begin t_inc <= 1; tsel <= 3'd4; end
                3'd4: begin t_inc <= 0; tcount <= tcount + 1'b1; tsel <= 3'd3; end
                3'd5: begin t_ena <= 1; tsel <= 3'd6; end
                3'd6: begin t_rst <= 1; tsel <= 3'd0; end      // running
                default: ;
            endcase
        end else if (engine != 2'd2) begin t_ena <= 0; t_rst <= 0; t_inc <= 0; t_srst <= 1; end
    end
    assign tt_ena = t_ena; assign tt_sel_inc = t_inc; assign tt_sel_rst_n = t_srst; assign tt_rst_n = t_rst;
    assign tt_ui  = (engine == 2'd2) ? cbyte : 8'd0;
    assign tt_uio = (engine == 2'd2) ? chip_cfg : 8'd0;

    // strip and stars: from this FPGA's engine, or from the chip
    wire ws_sel = chip_on ? chip_uo[0] : ws_out;
    // J4 is driven through a low-side MOSFET: FPGA high = line low. So send the inverse:
    // idle (line low) = pin high. A 1 k pull-up from J4 pin 1 (+5V) to J4 pin 3 makes the line's high level.
    assign ws_direct = ws_sel;
    assign pwm_r = ws_mode ? ~ws_sel : a_r;
    // star PWM from a set/reset flop (equality compares only, no carry-chain compare): on at the start of each
    // PWM period if the level isn't 0, off when the counter reaches the level
    reg st_g = 1'b0, st_b = 1'b0;
    always @(posedge clk) begin
        if (pcnt == 8'd0) begin st_g <= (star_g != 8'd0); st_b <= (star_b != 8'd0); end
        else begin
            if (pcnt == star_g) st_g <= 1'b0;
            if (pcnt == star_b) st_b <= 1'b0;
        end
    end
    assign pwm_g = ws_mode ? (live && (chip_on ? chip_uo[3] : st_g)) : a_g;
    assign pwm_b = ws_mode ? (live && (chip_on ? chip_uo[4] : st_b)) : a_b;

    // ---------------- telemetry -> ESP32 ----------------
    // every 10 ms and immediately on a beat: 0xFF, loud, level, beat count, bass, mid, high (all 0-254)
    reg [7:0] beat_cnt = 0; reg pend = 0; reg [3:0] t10 = 0;
    reg [3:0] tx_idx = 0; reg [7:0] snap_wsf = 0; reg tx_go = 0; reg [7:0] tx_data = 0; reg sending = 0;
    reg [7:0] snap_loud = 0, snap_lvl = 0, snap_cnt = 0, snap_b = 0, snap_m = 0, snap_h = 0;
    wire tx_busy;
    always @(posedge clk) begin
        tx_go <= 1'b0;
        if (beat) beat_cnt <= (beat_cnt >= 8'd253) ? 8'd0 : beat_cnt + 1'b1;
        if (ms_tick) t10 <= (t10 == 4'd9) ? 4'd0 : t10 + 1'b1;
        if (beat || (ms_tick && t10 == 4'd9)) pend <= 1'b1;
        if (!sending) begin
            if (pend && !beat) begin
                pend <= 1'b0; sending <= 1'b1; tx_idx <= 0; snap_wsf <= ws_frames;
                snap_loud <= (loud == 8'hFF) ? 8'hFE : loud;
                snap_lvl <= (level == 8'hFF) ? 8'hFE : level;
                snap_cnt <= beat_cnt;
                snap_b <= (lv_bass == 8'hFF) ? 8'hFE : lv_bass;
                snap_m <= (lv_mid == 8'hFF) ? 8'hFE : lv_mid;
                snap_h <= (lv_high == 8'hFF) ? 8'hFE : lv_high;
            end
        end else if (!tx_busy && !tx_go) begin
            case (tx_idx)
                4'd0: tx_data <= 8'hFF;
                4'd1: tx_data <= snap_loud;
                4'd2: tx_data <= snap_lvl;
                4'd3: tx_data <= snap_cnt;
                4'd4: tx_data <= snap_b;
                4'd5: tx_data <= snap_m;
                4'd6: tx_data <= snap_h;
                4'd7: tx_data <= rx_cmds;
                4'd8: tx_data <= snap_wsf;
                4'd9: tx_data <= (star_g == 8'hFF) ? 8'hFE : star_g;     // what the FPGA holds for the stars
                4'd10: tx_data <= (star_b == 8'hFF) ? 8'hFE : star_b;
                default: tx_data <= {engine == 2'd2, engine == 2'd1, dither, pwm_r, pwm_g, pwm_b, ws_mode, live};   // flags
            endcase
            tx_go <= 1'b1;
            tx_idx <= tx_idx + 1'b1;
            if (tx_idx == 4'd11) sending <= 1'b0;
        end
    end
    uart_tx #(.DIV(27)) u_tx (.clk(clk), .data(tx_data), .start(tx_go), .tx(uart_tx), .busy(tx_busy));

    // ---------------- LEDs ----------------
    reg [7:0] beat_led = 0;
    always @(posedge clk) if (beat) beat_led <= 8'd80; else if (ms_tick && beat_led != 0) beat_led <= beat_led - 1'b1;
    assign led0_n = (beat_led == 0);
    reg [24:0] hb = 0; always @(posedge clk) hb <= hb + 1'b1;
    assign led1_n = live ? ~hb[21] : hb[24];          // fast blink while laptop frames arrive
endmodule

// ------------------------------------------------------------------
// WS2812B: 800 kHz, GRB order, MSB first. At 27 MHz: bit = 34 cycles (1.26 us), '0' high 11 (0.41 us),
// '1' high 22 (0.81 us), then >= 300 us low to latch.
module ws2812 (input wire clk, input wire start, input wire [8:0] n, input wire live, input wire bank,
               input wire dither,
               input wire [7:0] ur, input wire [7:0] ug, input wire [7:0] ub,
               output reg [10:0] rd_addr = 0, input wire [7:0] rd_data, output reg dout = 1'b0,
               output reg [7:0] frames = 0);
    localparam T_BIT = 34, T_0H = 11, T_1H = 22, T_RES = 8100;
    reg [2:0] st = 0;            // 0 idle, 1 fetch, 2 wait, 3 correct, 6 latch, 4 bits, 5 reset
    reg [8:0] led = 0; reg [1:0] col = 0;   // col: 0 = G, 1 = R, 2 = B (wire order)
    reg [7:0] sh = 0; reg [2:0] bitn = 0; reg [13:0] cnt = 0;
    reg pend = 0;
    reg bank_l = 0;              // the bank being sent, held for the whole refresh
    reg [7:0] fcnt = 0;          // refresh counter: drives the dithering pattern
    // memory holds R, G, B per LED; the strip wants G, R, B
    wire [1:0] mcol = (col == 2'd0) ? 2'd1 : (col == 2'd1) ? 2'd0 : 2'd2;

    // ---- the pixel engine: brightness correction + temporal dithering, no per-LED memory ----
    // The frame holds linear levels v (0..255). Perceived brightness ~ v^2, so the LED level is
    // g = v*v + 2v (0..65535: 8 whole steps + 8 fraction bits). The fraction is shown over time: on each
    // refresh the LED gets the next step up when the fraction beats a threshold. The threshold is the
    // refresh counter, offset per LED and colour and bit-reversed, so every LED cycles through all 256
    // thresholds (the average is exact) in a well-spread order (no slow blinking), out of step with its
    // neighbours. Levels under a quarter step are shown as off: dithering them would blink visibly.
    reg [15:0] g = 0;
    wire [7:0] ph = fcnt + {led[6:0], 1'b0} + led[8:1] * 8'd37 + {col, 6'd0};
    wire [7:0] thr = {ph[0], ph[1], ph[2], ph[3], ph[4], ph[5], ph[6], ph[7]};
    wire up = (g[7:0] > thr) && (g[15:8] != 8'hFF);
    wire [7:0] dith = (g < 16'd64) ? 8'd0 : g[15:8] + up;

    always @(posedge clk) begin
        if (start) pend <= 1'b1;
        case (st)
            3'd0: begin
                dout <= 1'b0;
                if (pend || (dither && live)) begin     // dithering: refresh continuously (~265 Hz)
                    pend <= 1'b0; led <= 0; col <= 0; bank_l <= bank; st <= 3'd1;
                end
            end
            3'd1: begin rd_addr <= {bank_l, 10'd0} + led * 2'd3 + mcol; st <= 3'd2; end
            3'd2: st <= 3'd3;                                    // memory read latency
            3'd3: begin g <= rd_data * rd_data + {rd_data, 1'b0}; st <= 3'd6; end
            3'd6: begin
                sh <= !live ? (col == 2'd0 ? ug : col == 2'd1 ? ur : ub) : dither ? dith : rd_data;
                bitn <= 0; cnt <= 0; st <= 3'd4;
            end
            3'd4: begin
                dout <= (cnt < (sh[7] ? T_1H : T_0H));
                if (cnt == T_BIT - 1) begin
                    cnt <= 0;
                    sh <= {sh[6:0], 1'b0};
                    bitn <= bitn + 1'b1;
                    if (bitn == 3'd7) begin
                        if (col == 2'd2) begin
                            col <= 0;
                            if (led == n - 1'b1) begin st <= 3'd5; cnt <= 0; end
                            else begin led <= led + 1'b1; st <= 3'd1; end
                        end else begin col <= col + 1'b1; st <= 3'd1; end
                    end
                end else cnt <= cnt + 1'b1;
            end
            3'd5: begin
                dout <= 1'b0;
                if (cnt == T_RES) begin
                    st <= 3'd0; fcnt <= fcnt + 1'b1;
                    frames <= (frames == 8'd253) ? 8'd0 : frames + 1'b1;
                end else cnt <= cnt + 1'b1;
            end
            default: st <= 3'd0;
        endcase
    end
endmodule

module uart_rx #(parameter DIV = 234) (input wire clk, input wire rx, output reg [7:0] data, output reg valid);
    // 3-flop sync, then a glitch filter: the filtered line only changes after 5 equal samples (185 ns).
    // Pin 70 (this input) sits next to pin 71, which drives the LED strip with sharp edges; without the
    // filter that crosstalk shows up here as false start bits and broken bytes.
    reg [2:0] sync = 3'b111; always @(posedge clk) sync <= {sync[1:0], rx};
    reg [3:0] hist = 4'hF; reg r = 1'b1;
    always @(posedge clk) begin
        hist <= {hist[2:0], sync[2]};
        if ({hist, sync[2]} == 5'b11111) r <= 1'b1;
        else if ({hist, sync[2]} == 5'b00000) r <= 1'b0;
    end
    reg [8:0] cnt = 0; reg [3:0] bitn = 0; reg busy = 0; reg [7:0] sh = 0;
    always @(posedge clk) begin
        valid <= 1'b0;
        if (!busy) begin
            if (!r) begin busy <= 1; cnt <= DIV / 2 - 3; bitn <= 0; end     // filter delay ~ 5 cycles
        end else if (cnt == 0) begin
            cnt <= DIV - 1;
            if (bitn == 0) begin if (r) busy <= 0; else bitn <= 1; end          // start bit check
            else if (bitn <= 8) begin sh <= {r, sh[7:1]}; bitn <= bitn + 1'b1; end
            else begin busy <= 0; if (r) begin data <= sh; valid <= 1'b1; end end // stop bit
        end else cnt <= cnt - 1'b1;
    end
endmodule

module uart_tx #(parameter DIV = 234) (input wire clk, input wire [7:0] data, input wire start, output reg tx = 1'b1, output reg busy = 1'b0);
    reg [8:0] cnt = 0; reg [3:0] bitn = 0; reg [9:0] sh = 10'h3FF;
    always @(posedge clk) begin
        if (!busy) begin
            tx <= 1'b1;
            if (start) begin busy <= 1; sh <= {1'b1, data, 1'b0}; cnt <= DIV - 1; bitn <= 0; tx <= 1'b0; end
        end else if (cnt == 0) begin
            cnt <= DIV - 1;
            if (bitn == 9) busy <= 0;
            else begin bitn <= bitn + 1'b1; sh <= {1'b1, sh[9:1]}; tx <= sh[1]; end
        end else cnt <= cnt - 1'b1;
    end
endmodule

// I2S master for the ICS-43434 (L/R tied low = left slot). SCK = 27 MHz / 16 = 1.6875 MHz, 64 SCK per frame
// -> fs = 26.37 kHz. The mic changes SD on SCK falling edges; we sample on rising edges.
module i2s_rx (input wire clk, input wire rst, output reg sck = 0, output reg ws = 0, input wire sd,
               output reg signed [23:0] sample = 0, output reg valid = 0);
    reg [2:0] div = 0; reg [5:0] bitc = 0; reg [23:0] sh = 0; reg sd_s = 0;
    always @(posedge clk) begin
        valid <= 1'b0;
        sd_s <= sd;
        div <= div + 1'b1;
        if (div == 3'd7) begin
            sck <= ~sck;
            if (sck) begin                         // falling edge of SCK: advance bit counter, update WS
                bitc <= bitc + 1'b1;
                ws <= (bitc + 1'b1) >= 6'd32;      // WS low for left slot (bits 0-31), high for right
            end else begin                         // rising edge: sample SD
                // left slot data: MSB arrives on the 2nd SCK of the slot (I2S one-bit delay) -> bits 1..24
                if (bitc >= 6'd1 && bitc <= 6'd24) sh <= {sh[22:0], sd_s};
                if (bitc == 6'd25) begin sample <= sh; valid <= 1'b1; end
            end
        end
    end
endmodule

// Beat detector = M1 Python model in fixed point (shift-only one-pole filters), ~26.4 kHz sample rate.
//  bass = LP(~131 Hz) - LP(~33 Hz); rect = |bass|
//  fast: attack ~4.8 ms, release ~39 ms; slow: ~620 ms
//  beat when fast > ratio * slow and fast > floor, then 220 ms hold-off; re-arm when fast < 0.85 * ratio * slow
module beat_detect (input wire clk, input wire rst, input wire signed [23:0] x, input wire x_valid,
                    input wire [7:0] ratio8, input wire [7:0] floor_in,
                    output reg beat = 0, output reg [7:0] loud = 0, output reg [7:0] loud_slow = 0,
                    output reg [7:0] level = 0);
    // Q.16 fixed point accumulators, 48-bit signed
    reg signed [47:0] lp1 = 0, lp2 = 0;
    reg [47:0] fast = 0, slow = 0, lfast = 0, lslow = 0;
    wire signed [47:0] xin = {{8{x[23]}}, x, 16'd0};
    wire signed [47:0] band = lp1 - lp2;
    wire [47:0] rect = band[47] ? -band : band;
    wire [47:0] ax = x[23] ? -xin : xin;                     // |x|
    reg [15:0] hold = 0; reg armed = 1; reg [15:0] warm = 0;
    // ratio8 in 1/8: thr = slow * ratio8 / 8
    wire [55:0] thr = (slow * ratio8) >> 3;
    wire [55:0] rearm = (thr * 7) >> 3;                      // ~0.875 x thr
    wire [47:0] floor_q = {24'd0, floor_in, 16'd0};          // floor in 24-bit sample units
    always @(posedge clk) begin
        beat <= 1'b0;
        if (rst) begin lp1 <= 0; lp2 <= 0; fast <= 0; slow <= 0; hold <= 0; armed <= 1; warm <= 0; end
        else if (x_valid) begin
            lp1 <= lp1 + ((xin - lp1) >>> 5);
            lp2 <= lp2 + ((lp1 - lp2) >>> 7);
            if (rect > fast) fast <= fast + ((rect - fast) >> 7);
            else             fast <= fast - ((fast - rect) >> 10);
            slow <= slow + (rect >> 14) - (slow >> 14);
            if (hold != 0) hold <= hold - 1'b1;
            if (warm != 16'hFFFF) warm <= warm + 1'b1;
            if (warm > 16'd40000 && armed && hold == 0 && {8'd0, fast} > thr && fast > floor_q) begin
                beat <= 1'b1; armed <= 1'b0; hold <= 16'd5800;     // 220 ms at 26.37 kHz
            end else if (!armed && {8'd0, fast} < rearm) armed <= 1'b1;
            // loudness for brightness: full-band |x| fast (~10 ms) and slow (~2.5 s), auto-gained by the slow level
            if (ax > lfast) lfast <= lfast + ((ax - lfast) >> 8);   // (unsigned-safe one-pole)
            else            lfast <= lfast - ((lfast - ax) >> 8);
            lslow <= lslow + (lfast >> 16) - (lslow >> 16);
        end
    end
    // normalise: loud = lfast / lslow * 128 approx, using leading-one of lslow (cheap divide)
    function [5:0] msb; input [47:0] v; integer i; begin msb = 0; for (i = 0; i < 48; i = i + 1) if (v[i]) msb = i[5:0]; end endfunction
    wire [5:0] m = msb(lslow);
    wire [47:0] ln = (m >= 6'd7) ? (lfast >> (m - 6'd7)) : (lfast << (6'd7 - m));
    wire [47:0] lsn = (m >= 6'd7) ? (lslow >> (m - 6'd7)) : (lslow << (6'd7 - m));
    // absolute level: log2(lfast) in 1/4 steps (0 = silence / no mic)
    wire [5:0] mf = msb(lfast);
    wire [47:0] lfn = (mf >= 6'd2) ? (lfast >> (mf - 6'd2)) : (lfast << (6'd2 - mf));
    always @(posedge clk) begin
        level <= (lfast == 0) ? 8'd0 : {mf, lfn[1:0]};
        loud <= (ln > 48'd255) ? 8'd255 : ln[7:0];
        loud_slow <= (lsn > 48'd255) ? 8'd255 : lsn[7:0];
    end
endmodule

// 3-band envelope follower at ~26.4 kHz, outputs log2 levels in 1/4 steps (0 = silence)
//  bass: 2nd-order LP ~130 Hz
//  mid : 2nd-order LP ~1.1 kHz minus bass
//  high: input minus 2nd-order LP ~1.1 kHz
//  envelope: attack ~2.4 ms, release ~19 ms
module bands (input wire clk, input wire rst, input wire signed [23:0] x, input wire x_valid,
              output reg [7:0] bass = 0, output reg [7:0] mid = 0, output reg [7:0] high = 0);
    reg signed [47:0] lpb = 0, lpb2 = 0, lpm = 0, lpm2 = 0;   // 2nd-order (two cascaded one-poles) low-passes
    wire signed [47:0] xin = {{8{x[23]}}, x, 16'd0};
    wire signed [47:0] sb = lpb2, sm = lpm2 - lpb2, sh = xin - lpm2;
    wire [47:0] ab = sb[47] ? -sb : sb, am = sm[47] ? -sm : sm, ah = sh[47] ? -sh : sh;
    reg [47:0] eb = 0, em = 0, eh = 0;
    always @(posedge clk) begin
        if (rst) begin lpb <= 0; lpb2 <= 0; lpm <= 0; lpm2 <= 0; eb <= 0; em <= 0; eh <= 0; end
        else if (x_valid) begin
            lpb  <= lpb  + ((xin - lpb)  >>> 5);    // ~130 Hz
            lpb2 <= lpb2 + ((lpb - lpb2) >>> 5);
            lpm  <= lpm  + ((xin - lpm)  >>> 2);    // ~1.1 kHz
            lpm2 <= lpm2 + ((lpm - lpm2) >>> 2);
            if (ab > eb) eb <= eb + ((ab - eb) >> 6); else eb <= eb - ((eb - ab) >> 9);
            if (am > em) em <= em + ((am - em) >> 6); else em <= em - ((em - am) >> 9);
            if (ah > eh) eh <= eh + ((ah - eh) >> 6); else eh <= eh - ((eh - ah) >> 9);
        end
    end
    function [5:0] msb; input [47:0] v; integer i; begin msb = 0; for (i = 0; i < 48; i = i + 1) if (v[i]) msb = i[5:0]; end endfunction
    function [7:0] lg; input [47:0] v; reg [5:0] m; reg [47:0] n; begin
        m = msb(v);
        n = (m >= 6'd2) ? (v >> (m - 6'd2)) : (v << (6'd2 - m));
        lg = (v == 0) ? 8'd0 : {m, n[1:0]};
    end endfunction
    always @(posedge clk) begin
        bass <= lg(eb); mid <= lg(em); high <= lg(eh);
    end
endmodule
