<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

The light engine of [ledctl](https://github.com/silverajat/ledctl), a music-synced LED controller, in silicon.
A host (on ledctl, an FPGA that holds the frame) feeds the chip one byte at a time; the chip turns the bytes into
the WS2812B strip signal and dims two plain light strings.

- **Byte interface.** The chip toggles `REQ` (uo[1]) for each byte it wants. The host puts the byte on
  `ui[7:0]` within 12 clock cycles and holds it; the chip samples it 15 cycles after the toggle. `SOF` (uo[2])
  toggles at the start of every refresh, and the host restarts its stream. Toggles instead of pulses, so a host
  whose clock edge is a few ns off (across a socket) can't miss one.
- **Stream per refresh:** `N` (LEDs, 0-255), `STAR_A`, `STAR_B` (0-255 each), then `N` x (G, R, B) in the
  strip's wire order.
- **Brightness curve.** With `GAMMA` high, pixel bytes are linear levels `v`; the chip computes
  `g = v*v + 2v` (16 bits: 8 whole steps, 8 fraction) with a serial shift-add multiplier (8 cycles per byte,
  while the previous byte is being sent).
- **Temporal dithering.** With `DITHER` high, the fraction is shown over time: each refresh the LED gets the next
  step up when the fraction beats a threshold. The threshold is the refresh count, offset per LED and colour,
  bit-reversed, so every LED runs through all 256 thresholds (the average is exact) in a well-spread order and out
  of step with its neighbours. No per-LED memory is needed. Levels under 1/4 step show as off (they would blink).
  With `RUN` high the chip refreshes continuously, so with 115 LEDs the strip refreshes about 265 times a second.
- **WS2812B output** (uo[0]) at 27 MHz: 1.26 us bits, 0.41 / 0.81 us high, 300 us reset gap.
- **Star PWM** (uo[3], uo[4]): 8-bit, ~26 kHz, from set/reset flops (equality compares only), off when `RUN` is
  low. On ledctl they drive low-side MOSFETs for plain LED strings.

## How to test

Clock at 25-30 MHz (27 MHz nominal). Hold `RUN` (uio[0]) high, `GAMMA` and `DITHER` (uio[1], uio[2]) as wanted.

With a microcontroller as host (e.g. the demo board's RP2350): watch uo[1] and uo[2]; on each change of uo[2]
restart a byte list `[N, star_a, star_b, G0, R0, B0, G1, ...]`; on each change of uo[1] put the next byte of the
list on ui[7:0] (within 12 clock cycles). Connect a WS2812B strip's data input to uo[0] (3.3 V logic usually
drives a strip directly over a short wire). With `GAMMA` low the strip shows exactly the bytes sent.

Without a host: with `RUN` high and `ui` held at a constant byte `b`, the chip reads `N = b`, both star levels
`b`, and every pixel byte `b`, so a strip shows `b` LEDs at level `b` and both star outputs run at `b/256` duty.

## External hardware

A WS2812B strip on uo[0]; optionally two plain LED strings through MOSFETs on uo[3] and uo[4]. On the ledctl board
the chip sits in its own Tiny Tapeout socket and the FPGA serves the bytes from its frame buffer.
