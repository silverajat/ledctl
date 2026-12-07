# ledctl pixel engine: my Tiny Tapeout chip

The light engine of this board, as a 1x1 [Tiny Tapeout](https://tinytapeout.com) tile: brightness curve,
temporal dithering, WS2812B output and two star-light PWM channels, fed byte by byte by the board's FPGA.
How it works and the pinout: [docs/info.md](docs/info.md).

This folder is laid out exactly like the official
[ttsky-verilog-template](https://github.com/TinyTapeout/ttsky-verilog-template), so it can be copied into a new
repository made from the template as it is.

| | |
|---|---|
| top module | `tt_um_silverajat_ledctl_pixel` (`src/project.v`) |
| size | 1x1 tile (about 167 x 108 um) |
| clock | 27 MHz (25-30 MHz works) |
| est. area | 847 cells, 6,869 um2 of sky130_fd_sc_hd at the typical corner (yosys + ABC), 38% of a tile before placement |
| tests | 7 cocotb tests (`test/`): reset, exact bytes + bit timing, brightness curve, dithering averages over 256 refreshes, star PWM duty, N = 0, a slow host |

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
pip install -r requirements.txt     # cocotb; needs Icarus Verilog
make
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
