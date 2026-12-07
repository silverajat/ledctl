"""Update the board over Bluetooth: the firmware, or the FPGA design on its own.

    python ota.py fpga ledctl_v2.fs        # or a .img made by fs2h.py
    python ota.py app ledctl.ino.bin       # the firmware (arduino-cli's .ino.bin)

Stop the music brain first if it's connected over Bluetooth. Needs: pip install bleak
The board checks the CRC before switching: a broken transfer leaves the old firmware / design running.
"""
import asyncio
import os
import struct
import subprocess
import sys
import time
import zlib

SVC = "6e1d0001-8c2a-4f0e-9b1a-1edc7a5e0001"
OTA = "6e1d0005-8c2a-4f0e-9b1a-1edc7a5e0001"
ERR = {1: "bad offset", 2: "can't begin", 3: "CRC mismatch", 4: "write error"}
WINDOW = 8                                   # chunks in flight before waiting for the board


def fpga_image(path):
    """(data, jtag checksum) from a .img or a Gowin .fs"""
    if path.endswith(".fs"):
        img = path + ".img"
        here = os.path.dirname(os.path.abspath(__file__))
        subprocess.run([sys.executable, os.path.join(here, "fs2h.py"), path, img], check=True)
        path = img
    raw = open(path, "rb").read()
    assert raw[:4] == b"LFPG", "not an FPGA image"
    n, csum, crc = struct.unpack("<III", raw[4:16])
    data = raw[16:16 + n]
    assert zlib.crc32(data) & 0xFFFFFFFF == crc, "image CRC is wrong"
    return data, csum


async def main(target, path):
    from bleak import BleakClient, BleakScanner
    if target == "fpga":
        data, csum = fpga_image(path)
        tcode = 1
    else:
        data, csum = open(path, "rb").read(), 0
        tcode = 0
    crc = zlib.crc32(data) & 0xFFFFFFFF
    print(f"{target}: {len(data)} bytes, CRC {crc:08x}")

    dev = await BleakScanner.find_device_by_filter(
        lambda d, ad: d.name == "ledctl" or SVC in [u.lower() for u in (ad.service_uuids or [])], timeout=10.0)
    if not dev:
        sys.exit("board not found over Bluetooth (is it powered? is something else connected to it?)")
    # ask the board for its services every time: Windows otherwise reuses a cached list from older firmware
    async with BleakClient(dev, winrt=dict(use_cached_services=False)) as c:
        mtu = getattr(c, "mtu_size", 185) or 185
        chunk = max(20, min(480, mtu - 3 - 5))
        replies = asyncio.Queue()
        await c.start_notify(OTA, lambda _, d: replies.put_nowait(bytes(d)))

        got = [0]                            # bytes the board says it has

        async def reply(timeout=10.0):
            r = await asyncio.wait_for(replies.get(), timeout)
            if r[0] in ERR:
                sys.exit(f"board says: {ERR[r[0]]} (at byte {struct.unpack('<I', r[1:5])[0]})")
            got[0] = max(got[0], struct.unpack("<I", r[1:5])[0])
            return r

        await c.write_gatt_char(OTA, struct.pack("<BBI", 1, tcode, len(data)), response=True)
        await reply(30.0)
        t0 = time.time()
        offs = list(range(0, len(data), chunk))
        for i, off in enumerate(offs):
            # the board answers every chunk with the byte count it has; only every WINDOW-th write waits (for the
            # write and for that count), so several chunks are in flight. A lost chunk shows up as "bad offset".
            sync = (i % WINDOW == WINDOW - 1) or (i == len(offs) - 1)
            await c.write_gatt_char(OTA, struct.pack("<BI", 2, off) + data[off:off + chunk], response=sync)
            while not replies.empty():
                await reply()
            if sync:                         # wait until the board has everything sent so far
                while got[0] < min(off + chunk, len(data)):
                    await reply()
            if i % 50 == 0:
                done = off + chunk
                rate = done / max(0.001, time.time() - t0) / 1024
                print(f"\r  {min(done, len(data)) * 100 // len(data):3d}%  {rate:5.1f} KB/s", end="", flush=True)
        await c.write_gatt_char(OTA, struct.pack("<BII", 3, crc, csum), response=True)
        r = await reply(30.0)
        print(f"\r  100%  done in {time.time() - t0:.0f} s" + ("" if r[0] == 5 else f" (status {r[0]})"))
        print("the board is restarting with the new firmware" if target == "app" else "the FPGA is loading the new design")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("fpga", "app"):
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1], sys.argv[2]))
