"""Run the chip's tests without make (works on Windows too): python run_tests.py [test_name ...]

Same as `make` in this folder: Icarus Verilog simulates src/project.v inside tb.v, cocotb drives it from
test.py, and the waveform is written to tb.fst (open it with GTKWave, Surfer or surfer-project.org).
Needs iverilog on the PATH (OSS CAD Suite) and `pip install -r requirements.txt`.
"""
import sys
from pathlib import Path

from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"


def main():
    runner = get_runner("icarus")
    runner.build(
        sources=[SRC / "project.v", HERE / "tb.v"],
        hdl_toplevel="tb",
        includes=[SRC],
        build_dir=HERE / "sim_build" / "rtl",
        timescale=("1ns", "1ps"),
        always=True,
    )
    runner.test(
        hdl_toplevel="tb",
        test_module="test",
        test_dir=HERE,
        build_dir=HERE / "sim_build" / "rtl",
        testcase=sys.argv[1:] or None,
        waves=True,
        results_xml=str(HERE / "results.xml"),
    )


if __name__ == "__main__":
    main()
