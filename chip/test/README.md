# Tests

cocotb tests for the ledctl pixel engine. `tb.v` wraps the chip with a WS2812B decoder (it reads the strip signal
the way an LED would) and `test.py` plays the FPGA: it answers the chip's byte requests from a test frame.

| test | checks |
|---|---|
| `test_reset_quiet` | every output stays low after reset with RUN off |
| `test_raw_bytes_and_timing` | the strip gets exactly the bytes sent, with WS2812B bit timing (11 / 22 cycles high) |
| `test_brightness_curve` | each level comes out as v² + 2v |
| `test_dithering_averages` | over 256 refreshes, dim levels average to their exact target |
| `test_star_pwm` | the two star outputs have the right duty cycle |
| `test_zero_leds` | a frame with no LEDs still ends cleanly |
| `test_slow_host` | a host that answers late ends the refresh without garbage |

```sh
pip install -r requirements.txt
make                    # RTL simulation (Icarus Verilog); GATES=yes make for the gate-level netlist
python run_tests.py     # the same without make (works on Windows)
```

The waveform is written to `tb.fst` (open it in GTKWave or Surfer).
