"""ledctl music brain: listens to what the laptop plays and runs a light show
on the board's addressable strip, with a virtual copy at http://localhost:8766.

Two modes, switched automatically (or set on the bench):
  music  - the club show: beats, bars, drums, builds and drops; songs played before get a pre-planned
           show from their recording (songmap.py)
  cinema - films, YouTube, games: the strip takes the screen's colours and reacts to the sound
           (dialogue calm, score swells, impacts) (cinema.py)

  python brain.py                 # live: whatever Spotify / the laptop is playing
  python brain.py --wav song.wav  # test with a file
  python brain.py --leds 115     # strip length (default 115)
"""
import argparse
import copy
import random
import re
import subprocess
import wave
import base64
import collections
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from analysis import Analyzer
from show import Director, LOOKS
from genre import GenreNet
from board import Board
from prefs import Prefs, KNOBS
from show import PALETTES
from songmap import SongMap
from cinema import Screen, INTENSITY
from album import AlbumArt
import audio_in

HERE = os.path.dirname(os.path.abspath(__file__))
SESS = os.path.join(HERE, "sessions")
RECS = os.path.join(HERE, "recordings")

# A/B: which looks to try instead of the current one
LOOK_ALTS = {"wash": ["bassfloor", "sweep"], "bassfloor": ["wash", "stripes", "bounce"],
             "bounce": ["stripes", "punch", "split", "chase"], "stripes": ["bounce", "chase", "sweep"],
             "sweep": ["scanner", "swell", "stripes"], "chase": ["scanner", "stripes", "sweep"],
             "scanner": ["sweep", "chase", "peak"], "split": ["punch", "bounce"],
             "peak": ["scanner", "punch", "sweep"], "punch": ["peak", "split", "bounce"],
             "swell": ["sweep", "wash", "peak"], "sparkle": ["stripes", "glitter", "bounce"],
             "glitter": ["sparkle", "wash", "sweep"]}
KNOB_TRIES = {"exposure": (1.4, 0.7), "vocal": (1.8, 0.5), "release": (3.0, 0.4)}
KNOB_NAMES = {"exposure": "brightness", "white": "how much white", "vocal": "voice light", "pulse": "kick pulses",
              "release": "smoothness"}


class Recorder:
    """Saves each Spotify song you play (audio only, on this laptop) so the brain can be scored and
    tuned against reference answers worked out from the whole song."""

    def __init__(self, sr):
        self.sr = sr
        self.w = None
        self.path = None
        self.title = None
        self.frames = 0
        os.makedirs(RECS, exist_ok=True)

    @staticmethod
    def fname(title):
        return re.sub(r'[<>:"/\\|?*]', "_", title).strip()[:120]

    def feed(self, title, blk, silent_for):
        playing = title and " - " in title and not title.startswith("(")
        if self.w and (title != self.title or silent_for > 4.0):
            self.close()
        if not playing or silent_for > 0.5:
            return
        if self.w is None:
            p = os.path.join(RECS, self.fname(title) + ".wav")
            if os.path.exists(p):           # already have this song
                self.title = title
                return
            self.w = wave.open(p + ".part", "wb")
            self.w.setnchannels(2); self.w.setsampwidth(2); self.w.setframerate(self.sr)
            self.path, self.title, self.frames = p, title, 0
        self.w.writeframes((np.clip(blk, -1, 1) * 32767).astype(np.int16).tobytes())
        self.frames += len(blk)

    def close(self):
        if not self.w:
            return
        self.w.close()
        part = self.path + ".part"
        secs = self.frames / self.sr
        self.w = None
        if secs < 45:                      # skipped early: not worth keeping
            try: os.remove(part)
            except OSError: pass
            return
        os.replace(part, self.path)
        print(f"recorded {os.path.basename(self.path)} ({secs:.0f} s), working out the reference answers...")
        try:                               # runs in the background, needs torch + beat_this
            subprocess.Popen([sys.executable, os.path.join(HERE, "truth.py"), self.path], cwd=HERE,
                             stdout=open(self.path[:-4] + ".truth.log", "w"), stderr=subprocess.STDOUT)
        except Exception as e:  # noqa
            print("could not start truth.py:", e)
HOP = 512


class ModeSwitch:
    """music or cinema: Spotify playing or music on its own = music; speech or film effects = cinema.
    Switches only when the new answer holds for a few seconds."""

    def __init__(self):
        self.setting = "auto"
        self.active = "music"
        self.reason = "starting"
        self.want, self.since = None, 0.0

    def update(self, t, song, scene, silent, video=None):
        if self.setting != "auto":
            self.active, self.reason = self.setting, "set on the bench"
            return
        spotify = bool(song) and " - " in song and not song.startswith("(")
        sp, mu, fx = scene.get("speech", 0), scene.get("music", 0), scene.get("fx", 0)
        if video and not spotify:                  # a film / video in front: cinema, even when it has music
            want, why = "cinema", f"{video} is in front"
            if self.active != want:
                self.active, self.reason, self.want = want, why, None
            self.reason = why
            return
        if spotify:
            want, why = "music", "Spotify is playing"
        elif silent:
            return
        elif mu > 0.35 and sp < 0.25:
            want, why = "music", "music"
        elif sp > 0.3 or fx > 0.15:
            want, why = "cinema", "speech / film sounds"
        else:
            return
        if want == self.active:
            self.want, self.reason = None, why
            return
        if want != self.want:
            self.want, self.since = want, t
        if t - self.since >= (2.0 if spotify else 6.0):
            self.active, self.reason, self.want = want, why, None


def _np(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o).__name__)


def jdump(o):
    return json.dumps(o, default=_np)


# ---------------------------------------------------------------- what's in front (Windows)
VIDEO_SITES = ("netflix", "youtube", "prime video", "disney+", "disney plus", "hulu", "hbo", "crunchyroll",
               "twitch", "vimeo", "apple tv", "viu", "iqiyi", "hotstar", "plex", "jellyfin")
VIDEO_APPS = ("vlc.exe", "mpv.exe", "potplayer", "mpc-hc", "mpc-be", "wmplayer.exe", "video.ui.exe",
              "microsoft.media.player.exe", "netflix.exe", "kodi.exe", "plex.exe", "stremio.exe")
BROWSERS = ("firefox.exe", "chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe")


def video_in_front():
    """name of the video site / player in the foreground window, or None (Windows only)"""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    u32.GetForegroundWindow.restype = wintypes.HWND
    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return None
    n = u32.GetWindowTextLengthW(hwnd)
    t = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(hwnd, t, n + 1)
    title = t.value.lower()
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = k32.OpenProcess(0x1000, False, pid.value)
    exe = ""
    if h:
        buf = ctypes.create_unicode_buffer(260)
        sz = wintypes.DWORD(260)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            exe = os.path.basename(buf.value).lower()
        k32.CloseHandle(h)
    if any(a in exe for a in VIDEO_APPS):
        return exe.replace(".exe", "")
    if exe in BROWSERS:
        words = set(re.split(r"[^a-z0-9+]+", title))
        for s in VIDEO_SITES:
            if (" " in s and s in title) or s in words:
                return s.title() if s != "youtube" else "YouTube"
    return None


# ---------------------------------------------------------------- now playing (Windows)
def now_playing():
    """Spotify desktop shows 'Artist - Song' as its window title while playing."""
    if os.name != "nt":
        return ""
    import ctypes
    from ctypes import wintypes
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    titles = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, lp):
        if not u32.IsWindowVisible(hwnd):
            return True
        n = u32.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = k32.OpenProcess(0x1000, False, pid.value)
        if not h:
            return True
        buf = ctypes.create_unicode_buffer(260)
        sz = wintypes.DWORD(260)
        ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz))
        k32.CloseHandle(h)
        if ok and buf.value.lower().endswith("spotify.exe"):
            t = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, t, n + 1)
            titles.append(t.value)
        return True
    try:
        u32.EnumWindows(cb, 0)
    except Exception:
        return ""
    for t in titles:
        if " - " in t:
            return t
    return "(Spotify paused)" if titles else ""


# ---------------------------------------------------------------- engine
class Engine:
    def __init__(self, src, leds, board="auto", plan_dir=None):
        self.src = src
        self.board = Board(board)
        self.A = Analyzer(src.sr, hop=HOP)
        self.D = Director(leds)
        self.album = AlbumArt()                                  # colours from the album art of what's playing
        self.album_seen = 0
        self.album_on = True
        model = os.path.join(HERE, "ml", "yamnet.onnx")
        model = model if os.path.exists(model) else None
        self.G = GenreNet(src.sr, model) if model else None
        print("genre net:", "on" if self.G and self.G.ok else f"off ({self.G.err if self.G else 'yamnet.onnx not found'})")
        self.last_song = None
        self.prefs = Prefs(os.path.join(HERE, "prefs.json"))
        self.D.prefs = self.prefs
        self.recorder = None if isinstance(src, audio_in.WavSource) else Recorder(src.sr)
        self.plan = SongMap(plan_dir or RECS, src.sr, HOP)       # known songs: the pre-planned show
        self.modes = ModeSwitch()
        if self.prefs.d.get("mode") in ("auto", "music", "cinema"):
            self.modes.setting = self.prefs.d["mode"]           # music / movie: what you picked last time
        self.screen = None                                       # started the first time cinema mode runs
        self.screen_on = True
        self.V = None
        self.video = None                                        # a video site / player in front (polled)
        self.ab = False
        self.D2 = None
        self.q = None
        self.q_t = 0.0
        self.frame2 = None
        self.frame = np.zeros((leds, 3), np.uint8)
        self.lock = threading.Lock()
        self.song = ""
        self.hist = collections.deque(maxlen=200)       # ~10 s of states at 20 Hz
        self.events = collections.deque(maxlen=50)
        self.timeline = collections.deque(maxlen=600)  # last ~10 s at ~60 Hz for the page graph
        self.running = True
        self.t = 0.0
        self.cpu = 0.0
        os.makedirs(SESS, exist_ok=True)
        self.rec = open(os.path.join(SESS, time.strftime("session_%Y%m%d_%H%M%S.jsonl")), "a")
        self.last_rec = 0.0
        self.song_pos0 = time.time()

    def run(self):
        import traceback
        while self.running:
            try:
                self._run()
                return
            except Exception:
                traceback.print_exc()
                time.sleep(0.5)

    def _run(self):
        silence = np.zeros((HOP, 2), np.float32)
        while self.running:
            blk = self.src.read()
            if blk is None:
                if getattr(self.src, "done", False):
                    break
                blk = silence
            t0 = time.perf_counter()
            A = self.A
            A.process(blk)
            G = self.G
            if G is not None and G.ok:
                if not A.silence:
                    G.push(blk.mean(axis=1))
                if A.n % 25 == 0:
                    new_song = (self.song != self.last_song and self.last_song is not None) or A.silent_for > 3.0
                    if new_song and G.runs:
                        G.reset()
                        self.D.family = None
                    self.last_song = self.song
                    A.tempo_prior = G.tempo_prior
                    A.singing = G.singing
                    A.singing_known = G.runs > 2
                    self.D.set_genre(G.family, G.family_conf, G.valence, dict(G.fam_scores, _top=G.top_family), self.V if self.V is not None else A)
            if self.recorder is not None:
                self.recorder.feed(self.song, blk, A.silent_for)
            D = self.D
            if A.n % 25 == 0:
                scene = G.scene if (G is not None and G.ok) else {}
                self.modes.update(A.t, self.song, scene, A.silent_for > 2.0, self.video)
                D.scene = scene
                if D.mode != self.modes.active:
                    D.mode = self.modes.active
                    self.events.append({"t": round(A.t, 2), "k": "mode", "v": D.mode})
                    if D.mode == "cinema":
                        self.ab, self.D2, self.q = False, None, None
            # known songs (music mode): find where we are in the recording, lay its answers over the live analysis
            V = A
            if D.mode == "music":
                self.plan.set_song(self.song, A.t)
                self.plan.feed(A)
                if A.n % int(A.fps * 2) == 0:
                    self.plan.match_async()
                V = self.plan.view(A)
            # cinema mode: the screen's colours
            want_screen = D.mode == "cinema" and self.screen_on
            if want_screen and self.screen is None:
                self.screen = Screen()
            if self.screen is not None:
                self.screen.on = want_screen
                D.screen_on = want_screen and self.screen.ok
                D.screen_img = self.screen.get() if want_screen else None
            self.V = V
            fr = D.render(V, A.t, A.dt)
            fr2 = None
            if self.ab and D.mode == "music":
                if self.D2 is None or A.t - self.q_t > 45 or self._question_moot():
                    self.new_question()
                if self.D2 is not None:
                    self.D2.family = self.D.family
                    fr2 = self.D2.render(V, A.t, A.dt)
                    self.D2.events.clear()
            if self.board.mode != "off":
                self.board.push(fr, self.D.stars.out if self.D.stars.enabled else None)
                self.D.link_delay = self.board.link_delay()
            if self.album.version != self.album_seen:                   # a new song's cover
                self.album_seen = self.album.version
                if self.album_on:
                    self.D.set_album(self.album.hs)
            with self.lock:
                self.frame = fr
                self.frame2 = fr2
                self.t = A.t
                for e in self.D.events:
                    self.events.append({"t": round(A.t, 2), "k": e[0], "v": e[1]})
                self.D.events.clear()
                if V.drop:
                    self.events.append({"t": round(A.t, 2), "k": "drop", "v": "planned" if getattr(V, "planned", False) else ""})
                if V.section_change:
                    self.events.append({"t": round(A.t, 2), "k": "section", "v": getattr(V, "plan_label", V.section_id)})
                self.timeline.append((round(A.t, 3), round(A.energy_fast, 2), round(A.intensity, 2),
                                      int(A.hit_kick), int(A.hit_snare), int(A.hit_hat),
                                      int(V.beat_tick), int(V.beat_tick and V.downbeat), round(V.build, 2)))
            if A.t - self.last_rec >= 0.05:
                self.last_rec = A.t
                st = self.snapshot_state()
                self.hist.append(st)
                if A.n % 10 == 0 or A.beat_tick:
                    self.rec.write(jdump(st) + "\n")
            self.cpu = 0.98 * self.cpu + 0.02 * (time.perf_counter() - t0) / A.dt

    # ---------------- A/B taste learning
    def _question_moot(self):
        q = self.q
        if not q or q["type"] != "look":
            return False
        return self.D.look != q["key"]           # the director moved on: ask something new

    def new_question(self):
        D = self.D
        if D.look == "idle":
            self.D2 = None
            self.q = None
            return
        kinds = ["palette"] * 35 + ["look"] * 25 + ["knob"] * 40
        kind = random.choice(kinds)
        D2 = copy.copy(D)
        D2.S = copy.deepcopy(D.S)
        D2.ctx, D2.prev_ctx = dict(D.ctx), dict(D.prev_ctx)
        D2.out = D.out.copy()
        D2.over, D2.look_map, D2.events = dict(D.over), dict(D.look_map), []
        fam = D.family
        if kind == "look" and D.look in LOOK_ALTS:
            alt = random.choice(LOOK_ALTS[D.look])
            D2.look_map = {D.look: alt}
            D2._set_look(alt, self.A, fade=0.2)
            q = {"type": "look", "fam": fam, "key": D.look, "a": D.look, "b": alt, "what": "the pattern"}
        elif kind == "palette":
            mine = list(D.feel["palettes"])
            pool = [p for p in PALETTES if p != D.palette.name]
            inside = [p for p in mine if p != D.palette.name]
            alt = random.choice(inside if (inside and random.random() < 0.65) else pool)
            D2.force_palette = alt
            D2._set_palette(alt)
            q = {"type": "palette", "fam": fam, "key": "palette", "a": D.palette.name, "b": alt, "what": "the colours"}
        else:
            k = random.choice(list(KNOB_TRIES))
            cur = self.prefs.knob(fam, k)
            f = random.choice(KNOB_TRIES[k])
            lo, hi = KNOBS[k]
            alt = min(hi, max(lo, cur * f))
            D2.over = dict(D.over)
            D2.over[k] = alt / cur
            q = {"type": "knob", "fam": fam, "key": k, "a": cur, "b": round(alt, 3), "what": KNOB_NAMES[k]}
        q["flip"] = random.random() < 0.5            # blind: the new option is randomly on the left or right
        self.D2, self.q, self.q_t = D2, q, self.A.t

    def vote(self, side):
        """side: 1 = left strip, 2 = right strip, 0 = neither"""
        q = self.q
        if not q:
            return "no question"
        w = 0 if side == 0 else (side if not q["flip"] else 3 - side)   # 1 = current, 2 = the alternative
        self.prefs.vote(q, w)
        rec = {"wall": time.strftime("%Y-%m-%d %H:%M:%S"), "winner": w, "q": q, "song": self.song,
               "genre": self.G.label if self.G else None, "look": self.D.look, "int": round(self.A.intensity, 2)}
        with open(os.path.join(SESS, "votes.jsonl"), "a") as f:
            f.write(jdump(rec) + "\n")
        if w == 2:
            if q["type"] == "palette":
                self.D._set_palette(q["b"])
            elif q["type"] == "look":
                self.D._set_look(q["b"], self.A)
        self.D2 = None                            # next question on the next hop
        return "saved"

    def view_state(self):
        """the analysis as the bench shows it (with the known song's beat grid when there is one)"""
        s = self.A.state()
        V = self.V
        if V is not None and getattr(V, "planned", False):
            s.update(bpm=round(V.bpm, 1), conf=1.0, locked=True, phase=round(V.phase, 3), beat=V.beat,
                     bb=V.bar_beat, bar=V.bar, build=round(V.build, 2), sec=getattr(V, "plan_label", V.section_id))
        return s

    def snapshot_state(self):
        s = self.view_state()
        s.update(self.D.state())
        if self.G is not None:
            s.update(self.G.state())
        s.pop("pal_cols", None)
        s["song"] = self.song
        s["wall"] = round(time.time(), 2)
        return s

    def feedback(self, kind, note):
        with self.lock:
            rec = {"wall": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "note": note,
                   "song": self.song, "now": self.snapshot_state(), "last10s": list(self.hist)}
        with open(os.path.join(SESS, "feedback.jsonl"), "a") as f:
            f.write(jdump(rec) + "\n")
        self.rec.flush()


def make_handler(eng):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="text/plain"):
            b = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "web", "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if self.path.startswith("/stream"):
                return self.stream()
            return self._send(404, "not found")

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                body = {}
            D = eng.D
            if self.path == "/api":
                if "lock" in body and (body["lock"] == "auto" or body["lock"] in LOOKS):
                    D.lock = body["lock"]
                if "leds" in body:
                    with eng.lock:
                        D.resize(int(np.clip(int(body["leds"]), 8, 300)))
                if "brightness" in body:
                    D.brightness = float(np.clip(float(body["brightness"]), 0.0, 1))
                if "budget" in body:
                    D.budget_a = float(np.clip(float(body["budget"]), 0.3, 10))
                if "lookahead" in body:
                    D.lookahead = float(np.clip(float(body["lookahead"]), -0.2, 0.3))
                if "ab" in body:
                    eng.ab = bool(body["ab"])
                    if not eng.ab:
                        eng.D2, eng.q = None, None
                if "vote" in body:
                    return self._send(200, eng.vote(int(body["vote"])))
                if body.get("stars_test"):
                    D.stars.test(eng.A.t, 3.0)
                if "stars" in body:
                    D.stars.enabled = bool(body["stars"])
                if "album" in body:
                    eng.album_on = bool(body["album"])
                    D.set_album(eng.album.hs if eng.album_on else None)
                if "particles" in body:
                    D.particles_on = bool(body["particles"])
                if "halftime" in body:
                    D.halftime_on = bool(body["halftime"])
                if "stops" in body:
                    D.stops_on = bool(body["stops"])
                if "stereo" in body:
                    D.stereo_on = bool(body["stereo"])
                if "stereo_flip" in body:
                    D.stereo_flip = bool(body["stereo_flip"])
                if "dither" in body:
                    eng.board.dither = bool(body["dither"])
                if "engine" in body:
                    eng.board.engine = int(np.clip(int(body["engine"]), 0, 2))
                if "tt_addr" in body:
                    eng.board.tt_addr = int(np.clip(int(body["tt_addr"]), 0, 1023))
                if body.get("newpal"):
                    D._new_palette(eng.A)
                if body.get("mode") in ("auto", "music", "cinema"):
                    eng.modes.setting = body["mode"]
                    eng.modes.update(eng.A.t, eng.song, D.scene, False, eng.video)
                    eng.prefs.d["mode"] = body["mode"]                     # remembered after a restart
                    eng.prefs.save()
                if body.get("intensity") in INTENSITY:
                    D.cine.intensity = body["intensity"]
                if "screen" in body:
                    eng.screen_on = bool(body["screen"])
                if "flip" in body:
                    D.cine.flip = bool(body["flip"])
                if body.get("layout") in ("room", "screen"):
                    D.cine.layout = body["layout"]
                return self._send(200, "ok")
            if self.path == "/feedback":
                eng.feedback(body.get("kind", "note"), str(body.get("note", ""))[:500])
                return self._send(200, "saved")
            return self._send(404, "not found")

        def stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            last_ev = 0
            last_tl = 0.0
            try:
                while eng.running:
                    with eng.lock:
                        fr = eng.frame.tobytes()
                        fr2 = eng.frame2.tobytes() if eng.frame2 is not None else None
                        q = {k: eng.q[k] for k in ("what", "type")} if eng.q else None
                        if eng.q and eng.q["flip"] and fr2:
                            fr, fr2 = fr2, fr
                        a = eng.view_state()
                        d = eng.D.state()
                        g = eng.G.state() if eng.G is not None else {"glabel": "genre net off"}
                        evs = list(eng.events)
                        tl = [x for x in eng.timeline if x[0] > last_tl]
                    if tl:
                        last_tl = tl[-1][0]
                    new_ev = [e for e in evs if e["t"] > last_ev]
                    if new_ev:
                        last_ev = new_ev[-1]["t"]
                    msg = {"f": base64.b64encode(fr).decode(), "f2": base64.b64encode(fr2).decode() if fr2 else None,
                           "q": q, "ab": eng.ab, "board": eng.board.state(), "votes": eng.prefs.d["votes"], "a": a, "d": d, "g": g, "song": eng.song,
                           "ev": new_ev, "tl": tl, "cpu": round(eng.cpu * 100, 1),
                           "plan": eng.plan.state(), "known": eng.plan.n_known,
                           "mode": {"set": eng.modes.setting, "active": eng.modes.active, "why": eng.modes.reason,
                                    "screen": eng.screen_on, "screen_ok": (eng.screen.ok if eng.screen else None),
                                    "screen_err": (eng.screen.err if eng.screen else "")},
                           "src": eng.src.name, "sr": eng.src.sr,
                           "album": {"on": eng.album_on, "status": eng.album.status, "title": eng.album.title,
                                     "cols": [list((np.array(__import__("colorsys").hsv_to_rgb(h, s, 1.0)) * 255).astype(int))
                                              for h, s in (eng.album.hs or [])]},
                           "fx": {"particles": eng.D.particles_on, "stereo": eng.D.stereo_on, "flip": eng.D.stereo_flip,
                                  "halftime": eng.D.halftime_on, "stops": eng.D.stops_on}}
                    self.wfile.write(("data: " + jdump(msg) + "\n\n").encode())
                    self.wfile.flush()
                    time.sleep(1 / 60)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav")
    ap.add_argument("--leds", type=int, default=115)
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--board", default="auto", choices=["auto", "usb", "ble", "off"],
                    help="send the show to the real strip (auto: USB if plugged in, else Bluetooth)")
    args = ap.parse_args()

    src = audio_in.WavSource(HOP, args.wav) if args.wav else audio_in.open_loopback(HOP)
    print(f"audio: {src.name} @ {src.sr} Hz")
    eng = Engine(src, args.leds, "off" if args.wav else args.board,
                 plan_dir=os.path.dirname(os.path.abspath(args.wav)) if args.wav else None)
    if args.wav:
        eng.song = os.path.basename(args.wav)[:-4]            # a recording with a .truth.json plays as a known song
    threading.Thread(target=eng.run, daemon=True).start()

    def song_poll():
        while eng.running:
            try:
                if args.wav:
                    time.sleep(1.0)
                    continue
                try:
                    eng.video = video_in_front()
                except Exception:
                    eng.video = None
                s = now_playing()
                if s != eng.song:
                    eng.song = s
                    print("now playing:", s)
            except Exception:
                pass
            time.sleep(1.0)
    threading.Thread(target=song_poll, daemon=True).start()

    class Server(ThreadingHTTPServer):
        allow_reuse_address = False            # on Windows, reuse lets a second copy share the port silently
    try:
        srv = Server(("127.0.0.1", args.port), make_handler(eng))
    except OSError:
        print(f"Port {args.port} is busy: another copy of the music brain is already running. Close it first.")
        eng.running = False
        src.close()
        return
    srv.daemon_threads = True
    url = f"http://localhost:{args.port}"
    print("test bench:", url)
    if not args.no_browser:
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        eng.running = False
        src.close()


if __name__ == "__main__":
    main()
