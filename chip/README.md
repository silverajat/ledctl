# ledctl pixel engine: my Tiny Tapeout chip

[![chip GF180](https://github.com/silverajat/ledctl/actions/workflows/chip_gf.yaml/badge.svg)](https://github.com/silverajat/ledctl/actions/workflows/chip_gf.yaml) [![chip SkyWater 130](https://github.com/silverajat/ledctl/actions/workflows/chip.yaml/badge.svg)](https://github.com/silverajat/ledctl/actions/workflows/chip.yaml)

**Taped out on Tiny Tapeout GF 26g** (GlobalFoundries GF180, 1x1 tile), submitted 10 December 2026 at the NUS
*Make Your Own Chip* workshop. Submission repository: [silverajat/tt-ledctl-pixel](https://github.com/silverajat/tt-ledctl-pixel).

![the taped-out chip in 3D (GF180)](images/gf26g_3d_angle.jpg)

**[Spin it in 3D](https://gds-viewer.tinytapeout.com/?pdk=gf180mcuD&model=https%3A%2F%2Fraw.githubusercontent.com%2Fsilverajat%2Fledctl%2Fmain%2Fchip%2Flayout%2Fgf%2Ftt_um_silverajat_ledctl_pixel.oas)** (Tiny Tapeout's viewer)

The light engine of the ledctl board as a chip: brightness curve, temporal dithering, WS2812B strip output and
two star-light PWM channels, fed byte by byte by the board's FPGA. It keeps no frame in memory (it asks for each
byte just in time), which is what lets it fit in one tile. How it works and the pinout: [docs/info.md](docs/info.md).

| | |
|---|---|
| top module | `tt_um_silverajat_ledctl_pixel` ([`src/project.v`](src/project.v)) |
| process | GlobalFoundries GF180 (taped out); also built on SkyWater 130 |
| size | 1x1 tile: 346 x 161 µm on GF180, 161 x 112 µm on SkyWater 130 |
| clock | 27 MHz (25-30 MHz works); WS2812B bits of 34 cycles (1.26 µs), about 265 strip refreshes a second for 115 LEDs |
| layout, GF180 | 49.6% of the tile, 33 mm of wire ([`layout/gf/`](layout/gf/)) |
| layout, SkyWater 130 | 1,011 cells (154 flip-flops), 63% of the tile, 22 mm of wire ([`layout/`](layout/)) |
| checks | cocotb tests, layout (DRC, LVS, timing at 27 MHz), Tiny Tapeout precheck and gate-level tests pass on both |
| tests | 7 cocotb tests ([`test/`](test/)): reset, exact bytes and bit timing, brightness curve, dithering averages over 256 refreshes, star PWM duty, N = 0, a slow host |

| the GF180 layout, every cell | in 3D, from above |
|---|---|
| ![GF180 layout render](images/gf26g_layout_2d.jpg) | ![GF180 layout in 3D](images/gf26g_3d.jpg) |

## How it's built
Every push to `chip/` runs Tiny Tapeout's own flow on GitHub Actions, for both processes:

- [`chip_gf.yaml`](../.github/workflows/chip_gf.yaml): GF180, the taped-out version (with the GF template's
  [`gf/config.json`](gf/config.json) and gate-level [`gf/Makefile`](gf/Makefile)): layout, precheck, gate-level test.
- [`chip.yaml`](../.github/workflows/chip.yaml): SkyWater 130: cocotb tests, layout, precheck, gate-level test.

Each keeps its layout (GDS, OASIS, a render and the routing stats) in [`layout/gf/`](layout/gf/) and
[`layout/`](layout/). Open a `.gds` in KLayout with [`layout/sky130.lyp`](layout/sky130.lyp) for the SkyWater colours.

| step | tool |
|---|---|
| design | Verilog |
| simulation and tests | Icarus Verilog + cocotb, waveforms in GTKWave or Surfer |
| synthesis | Yosys |
| place, route, timing | OpenROAD |
| DRC and LVS | Magic, KLayout, Netgen |
| the whole RTL-to-GDS flow | LibreLane, on the GF180 and SkyWater 130 PDKs |
| looking at the layout | KLayout (2D), Tiny Tapeout GDS viewer (3D) |

## On the ledctl board
The board has the two Hirose DF12 sockets of the Tiny Tapeout chip carrier (J6 / J7, same pinout as the official
demo board), with every chip pin on the FPGA. The FPGA (`fpga/v2/ledctl_top.v`) has a light-engine switch, set
from the light bench:

- **FPGA**: the FPGA's own engine (the same algorithm, written first).
- **my chip (emulated in the FPGA)**: this exact `project.v`, compiled into the FPGA and fed by the same byte
  server the real chip will use.
- **my chip (Tiny Tapeout socket)**: the real chip: the FPGA forwards its 27 MHz clock, selects the project on the
  chip's mux (ctrl_sel_rst_n, then ctrl_sel_inc pulses up to the project number, then ctrl_ena), releases reset,
  serves the bytes and passes the chip's outputs to the strip and the star MOSFETs. The project number Tiny Tapeout
  assigns is set from the laptop (`tt_addr`).

## Run the tests
```sh
cd test
pip install -r requirements.txt     # cocotb; needs Icarus Verilog (OSS CAD Suite has it)
make                                # or: python run_tests.py (no make needed, works on Windows)
```

## Files
| | |
|---|---|
| [`src/project.v`](src/project.v) | the design |
| [`test/`](test/) | the cocotb tests and testbench |
| [`docs/info.md`](docs/info.md) | how it works and the pinout (the chip's datasheet page) |
| [`info.yaml`](info.yaml) | the Tiny Tapeout project description |
| [`gf/`](gf/) | the GF180 config and gate-level Makefile |
| [`layout/`](layout/), [`layout/gf/`](layout/gf/) | the built layouts |
| [`images/`](images/) | the pictures above |
