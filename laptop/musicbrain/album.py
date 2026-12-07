"""Colours from the album art of whatever is playing.

Windows shows the cover of the current song (Spotify, YouTube in a browser, most players) through its media
controls (GSMTC); this reads it every couple of seconds, and when the song changes it picks the cover's main
colours: hues that cover a good part of the image, saturated enough to be colours (grey, black and white parts
don't count: the strip never shows white). Two to four of them become the song's palette.

Needs (Windows): pip install pillow winrt-runtime winrt-Windows.Media.Control winrt-Windows.Storage.Streams
winrt-Windows.Foundation (or the older winsdk). Without them, or for a black-and-white cover, it returns nothing
and the director keeps the genre's palettes.
"""
import asyncio
import colorsys
import io
import threading
import time

import numpy as np


def cover_palette(img_bytes, max_cols=4):
    """[(hue, sat), ...] from an image, or None if it has no real colour (black and white / grey)"""
    from PIL import Image
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB").resize((48, 48))
    px = np.asarray(im, float).reshape(-1, 3) / 255.0
    mx, mn = px.max(axis=1), px.min(axis=1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    keep = (sat > 0.25) & (mx > 0.18)                        # colourful and not near-black
    if keep.sum() < 0.02 * len(px):
        return None
    hsv = np.array([colorsys.rgb_to_hsv(*p) for p in px[keep]])
    w = hsv[:, 1] * hsv[:, 2]                                # vivid pixels count more
    bins = 36
    hist = np.bincount((hsv[:, 0] * bins).astype(int) % bins, weights=w, minlength=bins)
    hist = hist + 0.5 * (np.roll(hist, 1) + np.roll(hist, -1))   # smooth across neighbouring bins
    cols = []
    for _ in range(max_cols):
        i = int(np.argmax(hist))
        if hist[i] <= 0 or (cols and hist[i] < 0.12 * cols[0][2]):
            break
        lo, hi = (i - 1) / bins, (i + 2) / bins              # the peak's pixels
        hh = hsv[:, 0]
        sel = ((hh - lo) % 1.0) < (hi - lo)
        if sel.sum():
            ang = 2 * np.pi * hh[sel]                        # mean hue on the circle
            h = (np.arctan2((np.sin(ang) * w[sel]).sum(), (np.cos(ang) * w[sel]).sum()) / (2 * np.pi)) % 1.0
            s = float(np.clip(np.average(hsv[sel, 1], weights=w[sel]) * 1.2, 0.78, 1.0))
        else:
            h, s = (i + 0.5) / bins, 0.9
        cols.append((round(float(h), 3), round(s, 2), float(hist[i])))
        for d in range(-3, 4):                               # nothing else within ~30 degrees of this hue
            hist[(i + d) % bins] = 0
    if not cols:
        return None
    hs = [(h, s) for h, s, _ in cols]
    if len(cols) == 1:                                       # one colour (on black / white): shades of it
        h, sat = hs[0]
        return [(h, sat), (round((h + 0.06) % 1, 3), sat), (round((h - 0.06) % 1, 3), sat), (round((h + 0.12) % 1, 3), sat)]
    k = 0
    while len(hs) < 4:                                       # palettes have four colours: near neighbours of the
        h, sat = hs[k % len(cols)]                           # main ones fill the rest
        hs.append((round((h + (0.05 if k % 2 == 0 else -0.05)) % 1.0, 3), sat))
        k += 1
    return hs


async def _now_playing():
    """(title, artist, cover bytes or None) of the current media session, or None"""
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
        from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions
    except ImportError:
        from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
        from winsdk.windows.storage.streams import Buffer, DataReader, InputStreamOptions
    mgr = await M.request_async()
    s = mgr.get_current_session()
    if s is None:
        return None
    p = await s.try_get_media_properties_async()
    data = None
    if p.thumbnail is not None:
        st = await p.thumbnail.open_read_async()
        n = int(st.size)
        if 0 < n < 8_000_000:
            buf = Buffer(n)
            await st.read_async(buf, n, InputStreamOptions.READ_AHEAD)
            r = DataReader.from_buffer(buf)
            b = bytearray(buf.length)
            r.read_bytes(b)
            data = bytes(b)
    return p.title or "", p.artist or "", data


class AlbumArt:
    """background reader: .hs is the current song's cover palette (or None), .version bumps on every change"""

    def __init__(self, period=2.0):
        self.hs, self.title, self.version, self.status = None, "", 0, "starting"
        self.period = period
        self._key = None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            import PIL  # noqa: F401
            try:
                import winrt.windows.media.control  # noqa: F401
            except ImportError:
                import winsdk  # noqa: F401
        except Exception:
            self.status = "off (pip install pillow winrt-Windows.Media.Control winrt-Windows.Storage.Streams)"
            return
        loop = asyncio.new_event_loop()
        while True:
            try:
                np_ = loop.run_until_complete(_now_playing())
                if np_:
                    title, artist, data = np_
                    key = (title, artist, len(data or b""))
                    if key != self._key and data:
                        self._key = key
                        self.title = f"{artist} - {title}"
                        self.hs = cover_palette(data)
                        self.version += 1
                        self.status = "cover colours" if self.hs else "cover has no strong colours"
            except Exception as e:  # noqa
                self.status = f"error: {e}"[:80]
            time.sleep(self.period)
