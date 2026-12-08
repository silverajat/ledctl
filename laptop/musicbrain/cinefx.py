"""Cinema effects on top of the scene colours (cinema.py). The room acts out what happens in the film, the way
a 4D cinema or a dark ride does, and stays dark otherwise:

  - directional light: a flash blooms from the side of the room where it happened on screen (or where the bang
    came from in the stereo sound); a bright thing moving across the picture (headlights, a ship, a fireball)
    is followed by a soft light travelling along the strip
  - afterglow: an explosion leaves a dim orange ember glow that flickers and dies out over a few seconds
  - environments: fire / candles (warm flicker), police lights (red and blue, in time with the screen),
    underwater (slow drifting ripples), storm (a dim cold glow between the lightning), night sky / space (the
    stars come on)
  - house lights: the room dims like a cinema when a film starts; when the credits roll the stars come up first,
    then a soft warm glow. If the film comes back (a post-credits scene) the lights go down again.

Everything is measured on the shrunk screen (letterbox bars cut off) and the sound net's speech / music / fx
scores, so it never knows the plot: only colour, brightness, where on screen something is, which way it moves,
flicker patterns and credits. Each environment has to hold for a moment before it starts, so a single odd frame
or a camera cut never sets it off.
"""
import math

import numpy as np

AMBER = np.array([1.0, 0.40, 0.06])
EMBER = np.array([1.0, 0.16, 0.01])
WARM = np.array([1.0, 0.50, 0.16])
RED = np.array([1.0, 0.0, 0.03])
BLUE = np.array([0.0, 0.10, 1.0])
SEA = np.array([0.0, 0.50, 0.95])
FOAM = np.array([0.15, 0.85, 1.0])
STORM = np.array([0.12, 0.28, 1.0])

ENVS = ("fire", "police", "underwater", "storm", "night")
LABEL = {"fire": "firelight", "police": "police lights", "underwater": "underwater", "storm": "storm",
         "night": "night sky"}
GH, GW = 24, 48                       # analysis grid


def hsv(img):
    mx, mn = img.max(axis=-1), img.min(axis=-1)
    c = mx - mn + 1e-9
    r, g, b = img[..., 0], img[..., 1], img[..., 2]
    h = np.where(mx == r, ((g - b) / c) % 6, np.where(mx == g, (b - r) / c + 2, (r - g) / c + 4)) / 6
    return h % 1.0, (mx - mn) / np.maximum(mx, 1e-3), mx


def bars_cropped(scr):
    """cut off letterbox / pillarbox bars: only whole rows / columns with nothing lit in them, and only when
    most of the picture is left (a dark scene with one lamp in it must not be cropped down to the lamp)"""
    h, w = scr.shape[:2]
    lit_r = np.where(scr.max(axis=(1, 2)) > 0.05)[0]
    lit_c = np.where(scr.max(axis=(0, 2)) > 0.05)[0]
    r0, r1, c0, c1 = 0, h, 0, w
    if len(lit_r) and lit_r[-1] - lit_r[0] + 1 >= 0.5 * h:
        r0, r1 = lit_r[0], lit_r[-1] + 1
    if len(lit_c) and lit_c[-1] - lit_c[0] + 1 >= 0.5 * w:
        c0, c1 = lit_c[0], lit_c[-1] + 1
    return scr[r0:r1, c0:c1]


def grid(img):
    h, w = img.shape[:2]
    return img[np.linspace(0, h - 1, GH).astype(int)][:, np.linspace(0, w - 1, GW).astype(int)]


def gauss(x, mu, sig):
    return np.exp(-0.5 * ((x - mu) / max(sig, 1e-3)) ** 2)


class CineFX:
    def __init__(self, n=115, seed=7):
        rng = np.random.default_rng(seed)
        self.rng = rng
        self.n = 0
        self._phases(n)
        self.fid = None                # the screen frame analysed last
        self.ft = None                 # time of that frame
        self.ref = None                # the picture, smoothed over ~0.5 s (what it looked like before a jump)
        self.prev_v = None             # last frame's brightness (for flicker)
        self.diff_pos = None           # where on screen (0 = left) the picture just got brighter, or None
        self.diff_col = None           # and the colour of what lit up
        # directional flash
        self.ev_t, self.ev_pos = -9.0, None
        # moving light
        self.trk = None                # screen position of the tracked light
        self.trk_t0 = 0.0
        self.trk_x0 = 0.0
        self.trk_vel = 0.0
        self.trk_amp = 0.0
        self.trk_tgt = 0.0
        self.trk_col = AMBER.copy()
        self.trk_lost = 0.0
        # embers
        self.ember = 0.0
        self.ember_pos = 0.5
        self.ember_col = AMBER.copy()
        # environments
        self.raw = dict.fromkeys(ENVS, 0.0)
        self.env_s = dict.fromkeys(ENVS, 0.0)
        self.cand, self.cand_for = None, 0.0
        self.env = None                # the environment the film is in now
        self.draw = None               # the one being drawn (fades out before the next one fades in)
        self.amt = 0.0
        self.rb = []                   # police: (red, blue) energy, last ~2 s
        self.fire_fl = 0.0
        self.fire_col = AMBER.copy()
        self.fire_w = np.full(GW, 1.0 / GW)
        self.storm_until = -99.0
        # house lights
        self.last_t = None
        self.house = 0.0               # warm glow on the strip
        self.house_tgt = 0.0
        self.stars_lvl = 0.0           # the star string
        self.stars_tgt = 0.0
        self.rows = []                 # credits: (time, row profile)
        self.scroll = 0.0              # evidence that the picture scrolls up (credits)
        self.cred_for = 0.0
        self.credits = False
        self.cred_t = 0.0
        self.not_cred = 0.0
        self.status = ""

    def _phases(self, n):
        if n != self.n:
            self.n = n
            self.f1 = self.rng.uniform(1.3, 3.5, n)
            self.f2 = self.rng.uniform(4.5, 9.0, n)
            self.p1 = self.rng.uniform(0, 1, n)
            self.p2 = self.rng.uniform(0, 1, n)

    # ---------------------------------------------------------------- analysis of each new screen frame
    def analyse(self, scr, C, scene, A, t):
        """scr: the whole shrunk screen (h, w, 3), or None. Call every render; works only on new frames."""
        if scr is None:
            self.diff_pos = self.diff_col = None
            return
        if self.fid is scr:
            return
        self.fid = scr
        fdt = 0.04 if self.ft is None else float(np.clip(t - self.ft, 0.01, 0.2))
        self.ft = t
        G = grid(bars_cropped(scr))
        hue, sat, v = hsv(G)
        g = G.mean(axis=2)
        cut = t < C.cut_until
        # where did it get brighter, and what colour? (for flashes: which side of the room blooms)
        self.diff_pos = self.diff_col = None
        if self.ref is not None:
            dd = np.clip(g - self.ref, 0, None)
            d = dd.sum(axis=0)
            if d.sum() > 0.02 * GH * GW:
                self.diff_pos = float((d * np.linspace(0, 1, GW)).sum() / d.sum())
                self.diff_col = (G * dd[:, :, None]).sum(axis=(0, 1)) / dd.sum()
            self.ref += (g - self.ref) * (1 - math.exp(-fdt / 0.5))
        else:
            self.ref = g.copy()
        self._track(G, v, C, t, fdt, cut)
        self._environments(G, hue, sat, v, C, scene, t, fdt, cut)
        Gr = grid(scr)                                         # credits: the whole screen, bars and all
        self._credits(scr, *hsv(Gr), C, scene, t, fdt)
        self.prev_v = v

    def _track(self, G, v, C, t, fdt, cut):
        """a bright, compact light moving across the picture"""
        prof = v.max(axis=0)
        prof = np.convolve(prof, np.ones(3) / 3, mode="same")
        base = float(np.median(prof))
        k = int(np.argmax(prof))
        peak = float(prof[k]) - base
        wide = float((prof - base > 0.5 * peak).mean()) if peak > 0 else 1.0
        found = peak > 0.3 and wide < 0.25 and float(v.mean()) < 0.4 and not cut
        x = k / (GW - 1)
        if found and self.trk is not None and abs(x - self.trk) < 0.2:
            vel = (x - self.trk) / fdt
            self.trk_vel += (vel - self.trk_vel) * (1 - math.exp(-fdt / 0.15))
            self.trk = x
            self.trk_lost = 0.0
            moving = abs(self.trk_vel) > 0.25 and abs(x - self.trk_x0) > 0.15 and t - self.trk_t0 > 0.25
            self.trk_tgt = min(0.6, 0.25 + peak * 0.6) if moving else 0.0
            if moving:
                col = G[:, k].reshape(-1, 3)
                c = col[int(np.argmax(col.max(axis=1)))]
                c = c / max(float(c.max()), 1e-3)
                if float(c.max() - c.min()) < 0.25:
                    c = AMBER                                  # white headlights etc: a warm light, never white
                self.trk_col += (c - self.trk_col) * 0.3
        elif found:
            self.trk, self.trk_x0, self.trk_t0, self.trk_vel = x, x, t, 0.0
            self.trk_tgt = 0.0
        else:
            self.trk_lost += fdt
            self.trk_tgt = 0.0
            if self.trk_lost > 0.3:
                self.trk = None
        if C.calm > 0.5:
            self.trk_tgt *= 0.4                                # people talking: keep it small

    def _environments(self, G, hue, sat, v, C, scene, t, fdt, cut):
        raw = dict.fromkeys(ENVS, 0.0)
        mean_v = float(v.mean())
        # fire / candles: warm, saturated, bright patches whose brightness keeps moving
        warm = ((hue < 0.11) | (hue > 0.96)) & (sat > 0.5) & (v > 0.3)
        wf = float(warm.mean())
        if self.prev_v is not None and warm.any() and not cut:
            fl = float(np.abs(v - self.prev_v)[warm].mean())
            self.fire_fl += (fl - self.fire_fl) * (1 - math.exp(-fdt / 0.4))
        # ...and they are the light in the scene (flames stand out), not a warm-lit room
        glow = warm.any() and (~warm).any() and float(v[warm].mean()) > 1.5 * float(v[~warm].mean())
        raw["fire"] = float(np.clip((wf - 0.025) / 0.08, 0, 1) * np.clip((self.fire_fl - 0.02) / 0.04, 0, 1)) \
            if glow else 0.0
        if wf > 0.01:
            c = G[warm].mean(axis=0)
            self.fire_col += (c / max(float(c.max()), 1e-3) - self.fire_col) * 0.1
            cw = warm.sum(axis=0).astype(float)
            self.fire_w += (cw / max(cw.sum(), 1e-6) - self.fire_w) * 0.1
        # police lights: red and blue patches taking turns
        red = ((hue < 0.03) | (hue > 0.95)) & (sat > 0.6) & (v > 0.4)
        blue = (hue > 0.55) & (hue < 0.7) & (sat > 0.6) & (v > 0.4)
        self.rb.append((t, float((v * red).mean()), float((v * blue).mean())))
        self.rb = [e for e in self.rb if t - e[0] < 2.0]
        if len(self.rb) > 12:
            r = np.array([e[1] for e in self.rb])
            b = np.array([e[2] for e in self.rb])
            if r.max() > 0.006 and b.max() > 0.006 and r.std() > 0.002 and b.std() > 0.002:
                rn, bn = r / r.max(), b / b.max()
                cc = float(np.corrcoef(rn, bn)[0, 1])
                flips = int((np.diff(np.sign(rn - bn)) != 0).sum())
                if cc < -0.2 and flips >= 3:
                    raw["police"] = 1.0
        # underwater: the whole picture, bottom included, in blue-green
        aqua = (hue > 0.42) & (hue < 0.62) & (sat > 0.3) & (v > 0.1)
        fa, fb = float(aqua.mean()), float(aqua[GH // 2:].mean())
        rm, bm = float(G[..., 0].mean()), float(G[..., 2].mean())
        if bm > 1.6 * rm:
            raw["underwater"] = float(np.clip((min(fa, fb) - 0.45) / 0.2, 0, 1))
        # storm: lightning a little while ago and the picture is still dark
        if t < self.storm_until and mean_v < 0.3:
            raw["storm"] = 1.0
        # night sky / space: a dark, cool picture, nobody talking
        if 0.015 < mean_v < 0.12 and bm > 1.25 * rm + 0.005 and C.calm < 0.3 and not self.credits \
                and raw["storm"] == 0.0:
            raw["night"] = 0.8
        if C.protected:
            raw = dict.fromkeys(ENVS, 0.0)
        self.raw = raw
        a = 1 - math.exp(-fdt / 1.0)
        for k in ENVS:
            self.env_s[k] += (raw[k] - self.env_s[k]) * a
        best = max(ENVS, key=lambda k: self.env_s[k])
        if self.env is not None and self.env_s[self.env] < 0.3:
            self.env = None
        if self.env_s[best] > 0.55 and best != self.env and \
                (self.env is None or self.env_s[best] > self.env_s[self.env] + 0.2):
            if self.cand != best:
                self.cand, self.cand_for = best, 0.0
            self.cand_for += fdt
            if self.cand_for > 0.8:
                self.env = best
        else:
            self.cand, self.cand_for = None, 0.0

    def _credits(self, img, hue, sat, v, C, scene, t, fdt):
        """credits: a dark picture with grey / white text, usually scrolling up, music and no talking"""
        lit = v > 0.15
        fl = float(lit.mean())
        dark = float(v.mean()) < 0.1 and 0.004 < fl < 0.3
        grey = float(sat[lit].mean()) < 0.25 if lit.any() else False
        quiet = scene.get("speech", 0.0) < 0.35 and C.sp_s < 0.35
        base = dark and grey and quiet
        # does the text scroll up? compare the row brightness with ~0.5 s ago
        rows = img.max(axis=2).mean(axis=1)
        rp = np.interp(np.linspace(0, len(rows) - 1, 96), np.arange(len(rows)), rows)
        self.rows.append((t, rp))
        self.rows = [e for e in self.rows if t - e[0] < 0.8]
        old = [e for e in self.rows if t - e[0] >= 0.45]
        up = False
        if old and base and rp.std() > 0.01:
            o = old[0][1]
            err = [float(np.abs(rp[:96 - s] - o[s:]).mean()) if s >= 0 else float(np.abs(rp[-s:] - o[:96 + s]).mean())
                   for s in range(-10, 11)]
            best = int(np.argmin(err)) - 10
            up = best >= 1 and err[best + 10] < 0.7 * err[10]    # the text moved up and lines up again
        self.scroll += ((1.0 if up else 0.0) - self.scroll) * (1 - math.exp(-fdt / 1.5))
        if base and (self.scroll > 0.4 or C.mu_s > 0.3):
            self.cred_for += fdt * (1.0 if self.scroll > 0.4 else 0.3)
            self.not_cred = 0.0
        else:
            self.not_cred += fdt
            if self.not_cred > 1.5:
                self.cred_for = 0.0
        if not self.credits and self.cred_for > 3.0:
            self.credits, self.cred_t = True, t
        elif self.credits and self.not_cred > 2.0:
            self.credits = False                               # the film is back (a post-credits scene)

    # ---------------------------------------------------------------- events from cinema.py
    def flash_event(self, t, A, flip, kind, col):
        """a flash just started. kind: 'screen' (lightning / flash on screen) or 'impact' (a bang)"""
        lr = float(np.clip(getattr(A, "lr", 0.0), -1, 1))
        if self.diff_pos is not None:
            u = self.diff_pos
        elif abs(lr) > 0.15:
            u = 0.5 + 0.4 * lr
        else:
            u = None
        self.ev_t = t
        self.ev_pos = None if u is None else (1 - u if flip else u)
        warmish = col is not None and col[0] > 0.6 and col[2] < 0.5 * col[0]
        if kind == "impact":
            self.ember = max(self.ember, 0.55)
        elif warmish:
            self.ember = max(self.ember, 0.35)                 # a fireball on screen
        else:
            self.storm_until = max(self.storm_until, t + 25.0)  # lightning: the storm stays a while
        if self.ember > 0 and (kind == "impact" or warmish):
            self.ember_pos = 0.5 if self.ev_pos is None else self.ev_pos
            c = AMBER if col is None or not warmish else col / max(float(col.max()), 1e-3)
            self.ember_col = 0.5 * np.asarray(c, float) + 0.5 * AMBER

    def flash_weight(self, R, t):
        """how much of the flash each LED gets: blooms out from where it happened"""
        if self.ev_pos is None:
            return np.ones(R.n)
        age = max(0.0, t - self.ev_t)
        sig = 0.10 + 0.45 * min(1.0, age / 0.5)
        return 0.15 + 0.85 * gauss(R.x, self.ev_pos, sig)

    def ring(self, R, t, flash):
        """a bright edge running outward from where it happened"""
        age = t - self.ev_t
        if age >= 0.7:
            return np.zeros(R.n)
        src = 0.5 if self.ev_pos is None else self.ev_pos
        d = np.abs(R.x - src) * (2.0 if self.ev_pos is None else 1.0)
        return np.exp(-0.5 * ((d - age / 0.7 * 0.8) / 0.06) ** 2) * (1 - age / 0.7) * flash

    # ---------------------------------------------------------------- the layer
    def render(self, R, C, D, t, dt, moments, flip):
        self._phases(R.n)
        out = np.zeros((R.n, 3))
        why = []
        # house lights: the film starting (cinema mode just came on)
        if self.last_t is None or t - self.last_t > 2.0:
            self.house, self.stars_lvl = 0.35, 0.3
        self.last_t = t
        if moments:
            if self.credits:
                age = t - self.cred_t
                self.stars_tgt = 0.6
                self.house_tgt = 0.3 if age > 5.0 else 0.0
            else:
                self.stars_tgt = 0.3 if self.draw == "night" else 0.0
                self.house_tgt = 0.0
        else:
            self.stars_tgt = self.house_tgt = 0.0
        up = self.house_tgt > self.house
        self.house += (self.house_tgt - self.house) * (1 - math.exp(-dt / (4.0 if up else 2.5)))
        st_up = self.stars_tgt > self.stars_lvl
        self.stars_lvl += (self.stars_tgt - self.stars_lvl) * (1 - math.exp(-dt / (2.0 if st_up else 1.5)))
        if self.house > 0.035:
            out = np.maximum(out, (WARM * self.house) * (0.75 + 0.25 * np.cos(math.pi * R.dc))[:, None])
            why.append("credits" if self.credits else "lights going down")
        elif self.credits:
            why.append("credits")
        # environments (moments mode: the room is otherwise dark)
        if moments:
            if self.draw != self.env:
                self.amt *= math.exp(-dt / 0.8)
                if self.amt < 0.03:
                    self.draw, self.amt = self.env, 0.0
            else:
                self.amt += ((1.0 if self.env else 0.0) - self.amt) * (1 - math.exp(-dt / 1.5))
            if self.draw and self.amt > 0.01 and not self.credits:
                lay = self._env_layer(R, C, t, flip) * self.amt * (0.7 if C.calm > 0.5 else 1.0)
                out = np.maximum(out, lay)
                why.append(LABEL[self.draw])
        # a moving light
        k = 1 - math.exp(-dt / (0.12 if self.trk_tgt > self.trk_amp else 0.5))
        self.trk_amp += (self.trk_tgt - self.trk_amp) * k
        if self.trk_amp > 0.02 and self.trk is not None:
            u = 1 - self.trk if flip else self.trk
            dirn = -1.0 if (self.trk_vel < 0) != flip else 1.0
            behind = (u - R.x) * dirn                           # > 0 behind the light
            tail = np.where(behind > 0, np.exp(-behind / 0.15), 0.0)
            spot = np.maximum(gauss(R.x, u, 0.05), tail * 0.6)
            out = np.maximum(out, spot[:, None] * self.trk_col * self.trk_amp)
            why.append("a light moving across")
        # embers after an explosion
        if self.ember > 0.02:
            fade = 1.0 - min(1.0, self.ember / 0.55)
            col = self.ember_col * (1 - fade) + EMBER * fade      # cools down to a deep red
            fl = 0.55 + 0.25 * np.sin(2 * math.pi * (self.f1 * t + self.p1)) \
                + 0.2 * np.sin(2 * math.pi * (self.f2 * t + self.p2))
            w = 0.3 + 0.7 * gauss(R.x, self.ember_pos, 0.25)
            out = np.maximum(out, (w * fl * self.ember)[:, None] * col)
            self.ember *= math.exp(-dt / 1.3)
            why.append("embers")
        self.status = " · ".join(why)
        return out

    def _env_layer(self, R, C, t, flip):
        e = self.draw
        x = R.x
        if e == "fire":
            u = np.linspace(0, 1, GW)
            wx = np.interp(1 - x if flip else x, u, np.convolve(self.fire_w, np.ones(9) / 9, mode="same"))
            wx = 0.4 + 0.6 * wx / max(float(wx.max()), 1e-6)
            fl = 0.55 + 0.25 * np.sin(2 * math.pi * (self.f1 * t + self.p1)) \
                + 0.2 * np.sin(2 * math.pi * (self.f2 * 0.7 * t + self.p2))
            col = 0.6 * self.fire_col + 0.4 * AMBER
            return (wx * fl * 0.4)[:, None] * col
        if e == "police":
            r = np.array([e_[1] for e_ in self.rb[-3:]]).mean() if self.rb else 0.0
            b = np.array([e_[2] for e_ in self.rb[-3:]]).mean() if self.rb else 0.0
            rm = max(max((e_[1] for e_ in self.rb), default=0.0), 1e-6)
            bm = max(max((e_[2] for e_ in self.rb), default=0.0), 1e-6)
            left = np.clip((0.55 - x) / 0.1, 0, 1)
            right = np.clip((x - 0.45) / 0.1, 0, 1)
            return 0.5 * (left[:, None] * RED * min(1.0, r / rm) + right[:, None] * BLUE * min(1.0, b / bm))
        if e == "underwater":
            c = 0.5 + 0.5 * np.sin(2 * math.pi * (x * 3.0 + t * 0.11)) * np.sin(2 * math.pi * (x * 5.3 - t * 0.17) + 1.0)
            c = c ** 2
            col = SEA[None, :] * (1 - c[:, None] * 0.6) + FOAM[None, :] * (c[:, None] * 0.6)
            return (0.10 + 0.22 * c)[:, None] * col
        if e == "storm":
            m = 0.5 + 0.5 * np.sin(2 * math.pi * (x * 1.5 - t * 0.05))
            return (0.06 + 0.04 * m)[:, None] * STORM
        return np.zeros((R.n, 3))                                # night: only the stars

    def stars(self, t):
        """the star string: (group 1, group 2). Slow twinkle that takes turns between the two groups."""
        if self.stars_lvl < 0.02:
            return 0.0, 0.0
        a = 0.8 + 0.2 * math.sin(2 * math.pi * t / 3.7)
        b = 0.8 + 0.2 * math.sin(2 * math.pi * t / 3.7 + math.pi)
        return self.stars_lvl * a, self.stars_lvl * b
