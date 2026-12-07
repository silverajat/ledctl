`timescale 1ns/1ps
module tb;
    reg clk = 0; always #18.518 clk = ~clk;
    reg rx = 1; reg sd = 0;
    wire wsd, tx, sck, ws, pr, pg, pb, l0, l1;
    ledctl_top dut (.clk(clk), .uart_rx(rx), .uart_tx(tx), .i2s_sck(sck), .i2s_ws(ws), .i2s_sd(sd),
                    .pwm_r(pr), .pwm_g(pg), .pwm_b(pb), .led0_n(l0), .led1_n(l1), .ws_direct(wsd));
    task sendb(input [7:0] b); integer i; begin
        rx = 0; #1000; for (i = 0; i < 8; i = i + 1) begin rx = b[i]; #1000; end rx = 1; #1000;
    end endtask
    task cmd(input [7:0] c, input [7:0] a, input [7:0] b, input [7:0] d); begin sendb(8'hA5); sendb(c); sendb(a); sendb(b); sendb(d); end endtask
    // 4 LEDs: R,G,B levels
    reg [7:0] lv [0:11];
    integer sum [0:11]; integer cntv [0:11]; integer flips [0:11]; integer prevv [0:11];
    integer i, k;
    task frame; begin sendb(8'hA7); sendb(8'd4); sendb(8'd0); for (k = 0; k < 12; k = k + 1) sendb(lv[k]); end endtask
    // record what the driver latches for each LED / colour
    always @(posedge clk) if (dut.u_ws.st == 3'd6 && dut.live && dut.u_ws.dither) begin : rec
        integer idx; idx = dut.u_ws.led * 3 + (dut.u_ws.mcol);
        sum[idx] = sum[idx] + dut.u_ws.dith; cntv[idx] = cntv[idx] + 1;
        if (cntv[idx] > 1 && dut.u_ws.dith != prevv[idx]) flips[idx] = flips[idx] + 1;
        prevv[idx] = dut.u_ws.dith;
    end
    initial begin
        lv[0]=0; lv[1]=7; lv[2]=8; lv[3]=12; lv[4]=16; lv[5]=23; lv[6]=40; lv[7]=100; lv[8]=128; lv[9]=200; lv[10]=254; lv[11]=255;
        for (i = 0; i < 12; i = i + 1) begin sum[i] = 0; cntv[i] = 0; flips[i] = 0; prevv[i] = 0; end
        #300000;
        cmd("N", 8'd4, 8'd0, 0); cmd("A", 1, 0, 0); cmd("D", 1, 0, 0);
        frame;
        // keep frames coming (live) while ~256 refreshes run: one frame every ~30 ms of sim time
        for (i = 0; i < 4; i = i + 1) begin #25000000; frame; end
        for (i = 0; i < 12; i = i + 1)
            $display("v=%3d  avg=%0d.%02d  ideal=%0d.%02d  refreshes=%0d  changes=%0d", lv[i],
                sum[i] / cntv[i], (sum[i] * 100 / cntv[i]) % 100,
                (lv[i]*lv[i] + 2*lv[i]) / 256, ((lv[i]*lv[i] + 2*lv[i]) * 100 / 256) % 100, cntv[i], flips[i]);
        $finish;
    end
endmodule
