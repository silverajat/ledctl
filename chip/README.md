# ledctl pixel engine: my Tiny Tapeout chip

[![chip GF180](https://github.com/silverajat/ledctl/actions/workflows/chip_gf.yaml/badge.svg)](https://github.com/silverajat/ledctl/actions/workflows/chip_gf.yaml) [![chip SkyWater 130](https://github.com/silverajat/ledctl/actions/workflows/chip.yaml/badge.svg)](https://github.com/silverajat/ledctl/actions/workflows/chip.yaml)

**Taped out on Tiny Tapeout GF 26g** (GlobalFoundries GF180, 1x1 tile), submitted 10 December 2026 at the NUS
*Make Your Own Chip* workshop. The submitted repository, on the GF template:
[silverajat/tt-ledctl-pixel](https://github.com/silverajat/tt-ledctl-pixel).

![the taped-out chip in 3D (GF180)](images/gf26g_3d_angle.jpg)

| the GF180 layout, every cell | in 3D, from above |
|---|---|
| ![GF180 layout render](images/gf26g_layout_2d.jpg) | ![GF180 layout in 3D](images/gf26g_3d.jpg) |

The light engine of this board, as a 1x1 [Tiny Tapeout](https://tinytapeout.com) tile: brightness curve,
temporal dithering, WS2812B output and two star-light PWM channels, fed byte by byte by the board's FPGA.
How it works and the pinout: [docs/info.md](docs/info.md).

This folder is laid out exactly like the official
[ttsky-verilog-template](https://github.com/TinyTapeout/ttsky-verilog-template), so it can be copied into a new
repository made from the template as it is.

| | |
|---|---|
| top module | `tt_um_silverajat_ledctl_pixel` (`src/project.v`) |
| size | 1x1 tile: 346 x 161 µm on GF180 (taped out), 161 x 112 µm on SkyWater 130 |
| clock | 27 MHz (25-30 MHz works) |
| layout, GF180 (the taped-out version) | 49.6% of the tile, 33 mm of wire; tests, layout, precheck and gate-level tests pass ([`layout/gf/`](layout/gf/)) |
| layout, SkyWater 130 (CI in this repo) | 1,011 cells (154 flip-flops), 63% of the tile placed, 22 mm of wire; no setup / hold violations at 27 MHz, DRC and LVS clean, precheck and gate-level tests pass |
| tests | 7 cocotb tests (`test/`): reset, exact bytes + bit timing, brightness curve, dithering averages over 256 refreshes, star PWM duty, N = 0, a slow host |

The same design on SkyWater 130 nm (the build in this repo's CI):

![the chip's layout on SkyWater 130](layout/gds_render.png)

**[Spin the taped-out chip in 3D](https://gds-viewer.tinytapeout.com/?pdk=gf180mcuD&model=https%3A%2F%2Fraw.githubusercontent.com%2Fsilverajat%2Fledctl%2Fmain%2Fchip%2Flayout%2Fgf%2Ftt_um_silverajat_ledctl_pixel.oas)** (GF180) · [the SkyWater version in 3D](https://gds-viewer.tinytapeout.com/?pdk=sky130A&model=https%3A%2F%2Fraw.githubusercontent.com%2Fsilverajat%2Fledctl%2Fmain%2Fchip%2Flayout%2Ftt_um_silverajat_ledctl_pixel.oas)
(Tiny Tapeout's viewer). Every push to `chip/` runs Tiny Tapeout's own flow on GitHub
(`.github/workflows/chip.yaml`: cocotb tests, LibreLane layout on SkyWater 130 nm, the tapeout precheck and the
gate-level test) and keeps the result in [`layout/`](layout/): the GDS, `stats.md` and a render.

## The tools (the "KiCad" of chips)
| step | tool | here |
|---|---|---|
| write the design | Verilog in any editor | `src/project.v` |
| simulate and test | Icarus Verilog + cocotb (Python), waveforms in GTKWave / Surfer | `test/` |
| synthesise to gates | Yosys | inside LibreLane |
| place, route, timing | OpenROAD | inside LibreLane |
| check (DRC, LVS) | Magic, KLayout, Netgen | inside LibreLane |
| the whole RTL to GDS flow | LibreLane (was OpenLane) on the SkyWater sky130 PDK | GitHub Actions |
| look at the layout | KLayout (2D), Tiny Tapeout GDS viewer (3D) | `layout/` |

On Windows, `workshop/` has double-click launchers: `OPEN_CHIP_LAYOUT.bat` (KLayout with the sky130 colours),
`OPEN_CHIP_3D.bat`, `RUN_CHIP_TESTS.bat` (the 7 tests with OSS CAD Suite, then the waveform in GTKWave) and
`OPEN_CHIP_CODE.bat`.

## On the ledctl board
The board has the two Hirose DF12 sockets of the Tiny Tapeout chip carrier (J6 / J7, same pinout as the official
demo board), with every chip pin on the FPGA. The FPGA (`fpga/v2/ledctl_top.v`) has a light-engine switch, set
from the light bench:

- **FPGA**: the FPGA's own engine (the same algorithm, written first).
- **my chip (emulated in the FPGA)**: this exact `project.v`, compiled into the FPGA, fed by the same byte server
  the real chip will use. Works today.
- **my chip (Tiny Tapeout socket)**: the real chip: the FPGA forwards its 27 MHz clock to the chip, selects the
  project on the chip's mux (ctrl_sel_rst_n, then ctrl_sel_inc pulses up to the project number, then ctrl_ena),
  releases reset, serves the bytes and passes the chip's outputs to the strip and the star MOSFETs.
  The project number is set from the laptop (`tt_addr`).

## Run the tests
```sh
cd test
pip install -r requirements.txt     # cocotb; needs Icarus Verilog (OSS CAD Suite has it)
make                                # or: python run_tests.py  (no make needed, works on Windows)
```

## Workshop day checklist
1. Log in to GitHub, open the [template](https://github.com/TinyTapeout/ttsky-verilog-template) (or the one the
   workshop gives you: use that shuttle's template), **Use this template** -> a new public repository.
2. Copy `src/project.v`, `test/tb.v`, `test/test.py`, `info.yaml` and `docs/info.md` from this folder over the
   template's files. Keep the template's own `src/config.json` and `.github/` (they belong to that shuttle).
3. In the repository's **Settings -> Pages**, set the source to **GitHub Actions** (the template's docs step needs it).
4. Push. On the **Actions** tab, `test` (the cocotb tests), `gds` (the real layout: it fails if the design doesn't
   fit the tile or misses timing) and `docs` should all go green. The `gds` run shows the tile's utilisation.
5. Submit the repository on [app.tinytapeout.com](https://app.tinytapeout.com) with the slot from the workshop.
6. Note the project number the shuttle gives the design: the board needs it (`tt_addr`) to select it on the chip.
