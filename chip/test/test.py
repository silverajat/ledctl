# SPDX-FileCopyrightText: © 2026 Rajat Gupta
# SPDX-License-Identifier: Apache-2.0
"""Tests for the ledctl pixel engine.

A model of the board's FPGA answers the chip's byte requests (REQ toggles) from a byte stream, restarting
at each SOF toggle; the testbench decodes the strip signal like a WS2812B LED would.
"""

import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, FallingEdge, ValueChange

CLK_NS = 37                          # ~27 MHz

RUN, DITHER, GAMMA = 1, 2, 4


def curve(v):
    """what the chip should show on average for a linear level v (8.8 fixed point)"""
    g = v * v + 2 * v
    return 0.0 if g < 64 else g / 256


class Host:
    """the FPGA side: serves header + pixel bytes on request"""

    def __init__(self, dut, stream, delay=3):
        self.dut, self.stream, self.delay, self.idx = dut, list(stream), delay, 0
        self.requests = 0
        cocotb.start_soon(self._sof())
        cocotb.start_soon(self._req())

    async def _sof(self):
        while True:
            await ValueChange(self.dut.sof)      # SOF toggles at each refresh
            self.idx = 0

    async def _req(self):
        while True:
            await ValueChange(self.dut.req)      # REQ toggles for each byte
            self.requests += 1
            await ClockCycles(self.dut.clk, self.delay)
            await FallingEdge(self.dut.clk)
            self.dut.ui_in.value = self.stream[self.idx] if self.idx < len(self.stream) else 0
            self.idx += 1


def frame(leds, star_a=0, star_b=0):
    """header + pixels; leds is a list of (G, R, B) in wire order"""
    out = [len(leds), star_a, star_b]
    for px in leds:
        out += list(px)
    return out


async def start(dut, cfg):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    dut.uio_in.value = cfg


async def collect(dut, nbytes, refreshes=1):
    """bytes the strip received, per refresh"""
    got = []
    cur = []
    while len(got) < refreshes:
        await RisingEdge(dut.rx_strobe)
        await FallingEdge(dut.clk)
        cur.append(int(dut.rx_byte.value))
        if len(cur) == nbytes:
            got.append(cur)
            cur = []
    return got


@cocotb.test()
async def test_reset_quiet(dut):
    """after reset, with RUN low, every output stays low"""
    await start(dut, 0)
    for _ in range(200):
        await FallingEdge(dut.clk)
        assert int(dut.uo_out.value) == 0


@cocotb.test()
async def test_raw_bytes_and_timing(dut):
    """gamma off: the strip gets exactly the bytes sent, with WS2812B bit timing"""
    leds = [(0x00, 0xFF, 0x5A), (0x81, 0x7E, 0x01), (0xC3, 0x3C, 0x99), (0x12, 0x34, 0x56)]
    Host(dut, frame(leds))
    await start(dut, RUN)
    want = [b for px in leds for b in px]
    got = await collect(dut, len(want), refreshes=3)
    for r in got:
        assert r == want, f"strip got {[hex(x) for x in r]}"
    # bit timing: high for 11 (0) or 22 (1) cycles. In the gate-level run the output rises a gate delay after
    # the clock edge, so the testbench's cycle counter misses the first cycle of each pulse: 10 / 21 there.
    highs = set()
    for _ in range(40):
        await FallingEdge(dut.ws)
        highs.add(int(dut.hcnt.value))
    ok = {11, 22} if os.environ.get("GATES") != "yes" else {10, 11, 21, 22}
    assert highs <= ok and len(highs) == 2, highs


@cocotb.test()
async def test_brightness_curve(dut):
    """gamma on, dither off: each level shows as the whole-step part of v^2 + 2v"""
    levels = [0, 7, 8, 16, 40, 100, 128, 200, 254, 255]
    leds = [(levels[i], levels[i + 1] if i + 1 < len(levels) else 0, 0) for i in range(0, len(levels), 2)]
    Host(dut, frame(leds))
    await start(dut, RUN | GAMMA)
    sent = [b for px in leds for b in px]
    got = (await collect(dut, len(sent), refreshes=2))[1]
    for v, out in zip(sent, got):
        assert out == int(curve(v)), f"level {v}: got {out}, want {int(curve(v))}"


@cocotb.test()
async def test_dithering_averages(dut):
    """gamma + dither: over 256 refreshes every level averages to its exact fractional value"""
    levels = [8, 12, 23, 40, 100, 201]
    leds = [tuple(levels[i:i + 3]) for i in range(0, len(levels), 3)]
    Host(dut, frame(leds))
    await start(dut, RUN | GAMMA | DITHER)
    sent = [b for px in leds for b in px]
    got = await collect(dut, len(sent), refreshes=256)
    for i, v in enumerate(sent):
        avg = sum(r[i] for r in got) / len(got)
        assert abs(avg - curve(v)) < 0.02, f"level {v}: average {avg:.3f}, want {curve(v):.3f}"
        changes = sum(1 for a, b in zip(got, got[1:]) if a[i] != b[i])
        dut._log.info(f"level {v:3d}: average {avg:.3f} (exact {curve(v):.3f}), {changes} changes in 256 refreshes")


@cocotb.test()
async def test_star_pwm(dut):
    """star outputs: duty = level / 256 at ~26 kHz, off when RUN is low"""
    Host(dut, frame([(1, 2, 3)], star_a=64, star_b=255))
    await start(dut, RUN)
    await ClockCycles(dut.clk, 3000)              # header loaded
    ha = hb = 0
    period = 1024
    for _ in range(4 * period):
        await FallingEdge(dut.clk)
        ha += int(dut.pwm_a.value)
        hb += int(dut.pwm_b.value)
    assert abs(ha / (4 * period) - 64 / 256) < 0.01, ha
    assert abs(hb / (4 * period) - 255 / 256) < 0.01, hb
    dut.uio_in.value = 0
    await ClockCycles(dut.clk, 2)
    for _ in range(period):
        await FallingEdge(dut.clk)
        assert int(dut.pwm_a.value) == 0 and int(dut.pwm_b.value) == 0


@cocotb.test()
async def test_zero_leds(dut):
    """N = 0: the strip gets no bits"""
    Host(dut, frame([]))
    await start(dut, RUN)
    for _ in range(20000):
        await FallingEdge(dut.clk)
        assert int(dut.ws.value) == 0


@cocotb.test()
async def test_slow_host(dut):
    """the host may answer up to 12 cycles after REQ"""
    leds = [(0xAA, 0x55, 0xF0), (0x0F, 0x80, 0x01)]
    Host(dut, frame(leds), delay=12)
    await start(dut, RUN)
    want = [b for px in leds for b in px]
    got = await collect(dut, len(want), refreshes=2)
    assert got[1] == want
