`default_nettype none
`timescale 1ns / 1ps

/* This testbench just instantiates the module and makes some convenient wires
   that can be driven / tested by the cocotb test.py.
*/
module tb ();

  // Dump the signals to a FST file. You can view it with gtkwave or surfer.
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  // Wire up the inputs and outputs:
  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  reg [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;
`ifdef GL_TEST
  wire VPWR = 1'b1;
  wire VGND = 1'b0;
`endif

  // Named outputs for the test
  wire ws    = uo_out[0];
  wire req   = uo_out[1];
  wire sof   = uo_out[2];
  wire pwm_a = uo_out[3];
  wire pwm_b = uo_out[4];

  // WS2812B receiver: decodes the strip signal like an LED would. A high time over 16 cycles is a 1.
  // rx_byte / rx_pos update and rx_strobe pulses for each byte; a low time over 400 cycles ends a refresh.
  reg [5:0]  hcnt = 0;
  reg [13:0] lcnt = 0;
  reg [7:0]  rx_sh = 0, rx_byte = 0;
  reg [2:0]  rx_bits = 0;
  reg [15:0] rx_pos = 0, rx_pos_next = 0;
  reg        rx_strobe = 0, ws_d = 0;
  reg [5:0]  last_high = 0;
  reg [15:0] refreshes = 0;
  always @(posedge clk) begin
    ws_d <= ws;
    rx_strobe <= 0;
    if (ws) begin hcnt <= hcnt + 1; lcnt <= 0; end
    else begin
      if (lcnt != 14'h3FFF) lcnt <= lcnt + 1;
      if (lcnt == 400 && rx_pos_next != 0) begin refreshes <= refreshes + 1; rx_pos_next <= 0; rx_bits <= 0; end
    end
    if (ws_d && !ws) begin                       // falling edge: one bit done
      last_high <= hcnt;
      rx_sh <= {rx_sh[6:0], (hcnt > 16)};
      rx_bits <= rx_bits + 1;
      if (rx_bits == 7) begin
        rx_byte <= {rx_sh[6:0], (hcnt > 16)};
        rx_pos <= rx_pos_next; rx_pos_next <= rx_pos_next + 1; rx_strobe <= 1;
      end
      hcnt <= 0;
    end
  end


  tt_um_silverajat_ledctl_pixel user_project (

      // Include power ports for the Gate Level test:
`ifdef GL_TEST
      .VPWR(VPWR),
      .VGND(VGND),
`endif

      .ui_in  (ui_in),    // Dedicated inputs
      .uo_out (uo_out),   // Dedicated outputs
      .uio_in (uio_in),   // IOs: Input path
      .uio_out(uio_out),  // IOs: Output path
      .uio_oe (uio_oe),   // IOs: Enable path (active high: 0=input, 1=output)
      .ena    (ena),      // enable - goes high when design is selected
      .clk    (clk),      // clock
      .rst_n  (rst_n)     // not reset
  );

endmodule
