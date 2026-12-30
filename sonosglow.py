"""SonosGlow: paints a Logitech RGB keyboard with whatever your Sonos is playing.

  python sonosglow.py             normal use
  python sonosglow.py --demo      fake music, no Sonos needed
  python sonosglow.py --ip 192.168.1.50   if your speakers aren't found by themselves
"""
import argparse, colorsys, ctypes, io, json, math, os, queue, sys, threading, time
import tkinter as tk
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import ttk
from urllib.parse import parse_qs, urlsplit

import requests
try:
    import truststore               # use Windows' trusted certificates, so covers load behind
    truststore.inject_into_ssl()    # TLS-inspecting firewalls and VPNs (Cloudflare WARP, Zscaler...)
except ImportError:
    pass
from PIL import Image, ImageTk

# ---- things to play with ---------------------------------------------------
FPS = 20
WAVE_SPEED = 0.06        # how fast colours drift (0 = still)
BRIGHTNESS = 1.0         # 0..1
RIPPLE_DEPTH = 0.12      # how much the shimmer dims keys (0 = flat, full brightness)
VOLUME_ALWAYS = True     # keep the volume bar lit on keys 1..0 all the time
VOLUME_SECONDS = 3.0     # after a change, how long the rest of the keyboard dims around the bar
SPLASH_SECONDS = 1.6     # track-change ripple
VOLUME_STEP = 3
SIMPLE_KEYBOARD = False  # True only for a keyboard without per-key lighting (one colour or 5 zones)
SONOS_URL = "https://play.sonos.com"   # the Sonos web app: search and pick music here
DECK_PORT = 47821       # the Stream Deck plugin talks to this, on this PC only
# ----------------------------------------------------------------------------

__version__ = "1.0.0"

COLS, ROWS = 21, 6       # the grid Logitech's SDK uses
WINDOWS = sys.platform == "win32"
CONFIG = Path(os.environ.get("APPDATA", Path.home())) / "sonosglow.json"
LOG = CONFIG.with_suffix(".log")     # %APPDATA%\sonosglow.log: why it stopped, if it ever does
DEFAULT_PALETTE = [(0, 120, 255), (130, 0, 255), (0, 220, 190)]


def resource(name):
    """A file from assets/, both from source and inside the packaged .exe."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "assets" / name


def mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def scale(c, k):
    return tuple(v * k for v in c)


def palette_from_art(img):
    """Pick up to 3 distinct colours from a cover, pushed vivid enough for LEDs."""
    img = img.convert("RGB").resize((64, 64))
    q = img.quantize(12)
    pal = q.getpalette()
    found = []
    for count, idx in q.getcolors():
        r, g, b = pal[idx * 3: idx * 3 + 3]
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s > 0.22 and v > 0.18:
            found.append((count * s * v, h, s))
    found.sort(reverse=True)
    chosen = []
    for _, h, s in found:
        if all(min(abs(h - o), 1 - abs(h - o)) > 0.07 for o, _ in chosen):
            chosen.append((h, s))
        if len(chosen) == 3:
            break
    if not chosen:                      # black-and-white cover
        return [(255, 255, 255), (90, 110, 150), (190, 210, 255)]
    if len(chosen) == 1:
        h, s = chosen[0]
        chosen.append(((h + 0.08) % 1, s))
    return [tuple(int(c * 255) for c in colorsys.hsv_to_rgb(h, max(s, 0.85), 1))
            for h, s in chosen]


def seconds(text):
    try:
        h, m, s = str(text).split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    except ValueError:
        return 0.0


class State:
    """What is playing. Replaced whole by the player thread, read by the window."""
    def __init__(self, **kw):
        self.title = self.artist = self.album = self.station = self.room = self.message = ""
        self.playing = False
        self.position = self.duration = 0.0
        self.volume = None
        self.palette = DEFAULT_PALETTE
        self.art = None
        self.stamp = time.monotonic()
        self.__dict__.update(kw)

    def progress(self):
        if self.duration <= 0:
            return None                 # radio has no length
        extra = time.monotonic() - self.stamp if self.playing else 0
        return min(1.0, (self.position + extra) / self.duration)


# ---- Sonos -----------------------------------------------------------------
class SonosPlayer(threading.Thread):
    def __init__(self, ip=None, room=None):
        super().__init__(daemon=True)
        self.ip, self.wanted = ip, room
        self.state = State(message="Looking for Sonos speakers...")
        self.rooms, self.commands = {}, queue.Queue()
        self._art_url, self._art, self._palette = None, None, DEFAULT_PALETTE
        self.poked = 0.0

    def send(self, command, value=None):
        if command == "volume":
            self.poked = time.monotonic()
        self.commands.put((command, value))

    def find(self):
        import soco
        if self.ip:
            zones = soco.SoCo(self.ip).visible_zones
        else:
            zones = soco.discover(timeout=5) or set()
        # two speakers can share a room name (e.g. two "Office" players): keep them together
        rooms = {}
        for z in sorted(zones, key=lambda z: z.ip_address):
            rooms.setdefault(z.player_name, []).append(z)
        self.rooms = rooms

    def pick(self):
        if self.wanted in self.rooms:
            return self.rooms[self.wanted][0]
        for zs in self.rooms.values():  # otherwise start with whichever is playing
            if self.transport(zs[0].group.coordinator) in ("PLAYING", "TRANSITIONING"):
                return zs[0]
        return self.rooms[sorted(self.rooms)[0]][0]

    def same_room(self, zone):
        return self.rooms.get(zone.player_name) or [zone]

    @staticmethod
    def transport(zone):
        return zone.get_current_transport_info()["current_transport_state"]

    def load_art(self, url):
        if url == self._art_url:
            return
        self._art_url, self._art, self._palette = url, None, DEFAULT_PALETTE
        if not url:
            return
        try:
            r = requests.get(url, timeout=5)
            r.raise_for_status()
            img = Image.open(io.BytesIO(r.content)).convert("RGB")
            self._palette, self._art = palette_from_art(img), img
        except Exception:
            pass                        # missing art is normal, keep default colours

    def poll(self, zone):
        lead = zone.group.coordinator   # grouped rooms report through one speaker
        mode = self.transport(lead)
        t = lead.get_current_track_info()
        stamp = time.monotonic()
        volume = zone.volume
        self.load_art(t["album_art"])
        try:
            station = lead.get_current_media_info().get("channel", "")   # e.g. a Pandora station
        except Exception:
            station = ""
        self.state = State(
            title=t["title"] or "Nothing playing", artist=t["artist"],
            album=t.get("album", ""), station=station,
            room=zone.player_name, playing=mode in ("PLAYING", "TRANSITIONING"),
            position=seconds(t["position"]), duration=seconds(t["duration"]),
            volume=volume, palette=self._palette, art=self._art, stamp=stamp)

    def act(self, zone, command, value):
        lead = zone.group.coordinator
        if command == "toggle":
            # streams can sit in TRANSITIONING while audible; treat it as playing
            lead.pause() if self.transport(lead) in ("PLAYING", "TRANSITIONING") else lead.play()
        elif command == "next":
            lead.next()
        elif command == "previous":
            lead.previous()
        elif command == "volume":
            for z in self.same_room(zone):  # every speaker with this room name
                z.set_relative_volume(value)

    def run(self):
        zone = None
        while True:
            try:
                if zone is None:
                    self.find()
                    if not self.rooms:
                        self.state = State(message="No Sonos found. Is this PC on the same network?")
                        time.sleep(5)
                        continue
                    zone = self.pick()
                    self.wanted = zone.player_name
                self.poll(zone)
            except Exception as e:
                zone = None
                self.state = State(message=f"Lost Sonos, retrying ({type(e).__name__})")
                time.sleep(3)
                continue
            try:
                batch = [self.commands.get(timeout=1)]
            except queue.Empty:
                continue
            while True:                 # take every waiting press at once, so held keys don't lag
                try:
                    batch.append(self.commands.get_nowait())
                except queue.Empty:
                    break
            volume = sum(v for c, v in batch if c == "volume")
            batch = [b for b in batch if b[0] != "volume"] + ([("volume", volume)] if volume else [])
            for command, value in batch:
                if command == "room":
                    self.wanted, zone = value, (self.rooms.get(value) or [None])[0]
                    break
                try:
                    self.act(zone, command, value)
                except Exception:
                    pass                # e.g. "next" on a radio station


class DemoPlayer:
    """Three invented songs, so you can see the lights without a speaker."""
    SONGS = [("Neon Harbor", "The Placeholders", [(255, 0, 120), (90, 0, 255), (0, 190, 255)]),
             ("Slow Ember", "Test Pattern", [(255, 60, 0), (255, 170, 0), (200, 0, 40)]),
             ("Fern Signal", "Lorem & Ipsum", [(0, 255, 90), (0, 180, 200), (190, 255, 0)])]

    def __init__(self):
        self.i, self.pos, self.playing, self.volume = 0, 20.0, True, 35
        self.last, self.rooms, self.wanted = time.monotonic(), {"Demo room": None}, "Demo room"
        self.poked = 0.0

    def start(self):
        pass

    def send(self, command, value=None):
        if command == "toggle":
            self.playing = not self.playing
        elif command in ("next", "previous"):
            self.i, self.pos = (self.i + (1 if command == "next" else -1)) % 3, 0.0
        elif command == "volume":
            self.volume, self.poked = max(0, min(100, self.volume + value)), time.monotonic()

    @property
    def state(self):
        now = time.monotonic()
        if self.playing:
            self.pos += now - self.last
        self.last = now
        if self.pos > 60:
            self.send("next")
        title, artist, pal = self.SONGS[self.i]
        art = Image.new("RGB", (3, 1))
        art.putdata(pal)
        return State(title=title, artist=artist, room="Demo room", playing=self.playing,
                     position=self.pos, duration=60, volume=self.volume, palette=pal,
                     art=art.resize((200, 200), Image.BICUBIC))


# ---- lighting --------------------------------------------------------------
class Lights:
    """Turns State into a 21x6 grid of colours."""
    def __init__(self):
        self.track = self.volume = None
        self.splash = self.volume_until = -99.0
        self.palette = list(DEFAULT_PALETTE)
        self.phase, self.last, self.poked = 0.0, None, 0.0

    def frame(self, s, now, poked=0.0):
        if poked > self.poked:          # a volume key was pressed: show the bar now, not next poll
            self.poked, self.volume_until = poked, now + VOLUME_SECONDS
        grid = self._frame(s, now)
        return [[tuple(max(0, min(255, int(v * BRIGHTNESS))) for v in c) for c in r] for r in grid]

    def _frame(self, s, now):
        if s.playing and self.last is not None:
            self.phase += (now - self.last) * WAVE_SPEED
        self.last = now
        if s.message:
            glow = 0.10 + 0.08 * math.sin(now * 2)
            return [[scale((60, 110, 255), glow)] * COLS for _ in range(ROWS)]
        track = (s.title, s.artist)
        if track != self.track:
            if self.track is not None:
                self.splash = now
            self.track = track
        if s.volume != self.volume:
            if self.volume is not None:
                self.volume_until = now + VOLUME_SECONDS
            self.volume = s.volume
        # ease towards the new cover's colours instead of snapping
        target = [s.palette[i % len(s.palette)] for i in range(3)]
        self.palette = [mix(a, b, 0.12) for a, b in zip(self.palette, target)]

        level = 1.0 if s.playing else 0.18 + 0.07 * math.sin(now * 1.5)
        grid = []
        for y in range(ROWS):
            row = []
            for x in range(COLS):
                p = (x / COLS + y * 0.05 - self.phase) % 1 * 3
                i = int(p)
                c = mix(self.palette[i % 3], self.palette[(i + 1) % 3], p - i)
                peak = max(c)               # blending two colours dims them; lift back to full
                if peak > 1:
                    c = scale(c, 255 / peak)
                ripple = 1 - RIPPLE_DEPTH * (1 - math.sin(x * 0.7 + y * 0.9 - now * 2.2)) / 2
                row.append(scale(c, level * ripple))
            grid.append(row)

        progress = s.progress()         # F1..F12
        if progress is not None:
            for k in range(12):
                fill = max(0.0, min(1.0, progress * 12 - k))
                grid[0][k + 1] = scale(mix(scale(self.palette[0], 0.08), (255, 255, 255), fill),
                                       1 if s.playing else 0.35)
        changed = now < self.volume_until
        if (VOLUME_ALWAYS or changed) and s.volume is not None:   # keys 1..0, each key = 10
            if changed:                                          # dim the rest so the bar stands out
                grid = [[scale(c, 0.15) for c in r] for r in grid]
            for k in range(10):
                fill = max(0.0, min(1.0, s.volume / 10 - k))
                if k == 0 and s.volume > 0:
                    fill = max(fill, 0.5)                       # very low volume still lights key 1
                lit = (min(255, 51 * k), 255 - 18 * k, 0)       # green, through yellow, to red
                grid[1][k + 1] = mix((45, 45, 45), lit, fill)
        age = now - self.splash
        if 0 <= age < SPLASH_SECONDS:   # ring spreading from the middle
            for y in range(ROWS):
                for x in range(COLS):
                    d = math.hypot(x - 7, (y - 3) * 1.6)
                    hit = max(0.0, 1 - abs(d - age * 12) / 2.2)
                    grid[y][x] = mix(grid[y][x], (255, 255, 255), hit)
        return grid


class Keyboard:
    """Logitech LED SDK, using the DLL that G HUB installs."""
    SINGLE, RGB, PER_KEY = 1, 2, 4

    def __init__(self, path=None):
        self.dll, self.status = None, ""
        path = path or self.locate()
        if not path:
            self.status = "Keyboard: G HUB not found (preview only)"
            return
        try:
            self.dll = ctypes.CDLL(str(path))
            for name in ("LogiLedInit", "LogiLedSetTargetDevice", "LogiLedSetLighting",
                         "LogiLedSetLightingFromBitmap", "LogiLedSaveCurrentLighting",
                         "LogiLedRestoreLighting"):
                getattr(self.dll, name).restype = ctypes.c_bool
            if not self.dll.LogiLedInit():
                self.dll, self.status = None, "Keyboard: G HUB isn't answering. Is it running?"
                return
            time.sleep(0.5)             # the SDK connects in the background
            self.dll.LogiLedSetTargetDevice(7)
            self.dll.LogiLedSaveCurrentLighting()
            self.status = "Keyboard: connected to G HUB"
        except (OSError, AttributeError) as e:
            self.dll, self.status = None, f"Keyboard: couldn't load Logitech SDK ({e})"

    @staticmethod
    def locate():
        if not WINDOWS:
            return None
        bits = "x64" if sys.maxsize > 2**32 else "x86"
        base = Path(os.environ.get("ProgramW6432", r"C:\Program Files"))
        options = [Path(__file__).parent / "LogitechLedEnginesWrapper.dll",
                   base / "LGHUB" / "sdks" / f"sdk_legacy_led_{bits}.dll",
                   base / "LGHUB" / f"sdk_legacy_led_{bits}.dll",
                   base / "Logitech Gaming Software" / "SDK" / "LED" / bits / "LogitechLed.dll"]
        return next((p for p in options if p.exists()), None)

    def show(self, grid):
        if not self.dll:
            return
        raw = bytearray()
        for row in grid:
            for r, g, b in row:
                raw += bytes((b, g, r, 255))
        # G HUB doesn't keep the one-colour and zone calls off per-key keyboards like the G915,
        # so they painted over the volume and progress bars. Per-key picture only, unless asked.
        if SIMPLE_KEYBOARD:
            pct = lambda c: [int(v * 100 / 255) for v in c]
            self.dll.LogiLedSetTargetDevice(self.RGB)
            self.dll.LogiLedSetLighting(*pct(grid[3][7]))
            zone = getattr(self.dll, "LogiLedSetLightingForTargetZone", None)
            if zone:
                for z in range(5):
                    zone(0, z + 1, *pct(grid[3][z * 4 + 2]))
        self.dll.LogiLedSetTargetDevice(self.PER_KEY)
        self.dll.LogiLedSetLightingFromBitmap((ctypes.c_ubyte * len(raw)).from_buffer(raw))

    def close(self):
        if self.dll:
            self.dll.LogiLedSetTargetDevice(7)
            self.dll.LogiLedRestoreLighting()
            self.dll.LogiLedShutdown()


# ---- Ctrl+Alt hotkeys (Windows) --------------------------------------------
# each action tries its keys in order and keeps the first one no other app has taken
HOTKEYS = [((0x20, 0x50), "toggle", None),            # Space, else P
           ((0x27,), "next", None), ((0x25,), "previous", None),
           ((0x26,), "volume", VOLUME_STEP), ((0x28,), "volume", -VOLUME_STEP)]
KEY_NAMES = {0x20: "Space", 0x50: "P", 0x27: "Right", 0x25: "Left", 0x26: "Up", 0x28: "Down"}


def listen_hotkeys(player):
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    for i, (keys, _, _) in enumerate(HOTKEYS):
        if not any(user32.RegisterHotKey(None, i, 0x0001 | 0x0002 | 0x4000, vk) for vk in keys):
            print("Ctrl+Alt+" + " / ".join(KEY_NAMES[k] for k in keys) +
                  " is already used by another app, so it won't work here.")
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == 0x0312 and msg.wParam < len(HOTKEYS):
            _, command, value = HOTKEYS[msg.wParam]
            player.send(command, value)


# ---- Stream Deck link --------------------------------------------------------
def art_tile(img, cols, rows, x, y, size=144, gap=0.22):
    """One key's slice of the cover when it is spread over cols x rows keys."""
    w, h = cols + (cols - 1) * gap, rows + (rows - 1) * gap
    unit = min(img.width / w, img.height / h)       # pixels per key, cropped to fit
    left = (img.width - w * unit) / 2 + x * (1 + gap) * unit
    top = (img.height - h * unit) / 2 + y * (1 + gap) * unit
    return img.resize((size, size), Image.LANCZOS, box=(left, top, left + unit, top + unit))


class DeckLink:
    """Small local web server. Listens on 127.0.0.1 only, so nothing else on the network can use it."""
    COMMANDS = {"toggle": ("toggle", None), "next": ("next", None), "previous": ("previous", None),
                "volume_up": ("volume", VOLUME_STEP), "volume_down": ("volume", -VOLUME_STEP)}

    def __init__(self, player, port=DECK_PORT):
        self.player, self.state, self.want_sonos = player, State(message="Starting"), False
        link = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5

            def reply(self, code, body=b"", kind="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def allowed(self):
                # web pages can't add this header without permission, so they can't press buttons;
                # the Host check stops a DNS-rebinding page from posing as this PC
                return (self.headers.get("X-SonosGlow") == "1" and
                        self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"))

            def do_GET(self):
                if not self.allowed():
                    return self.reply(403)
                url, s = urlsplit(self.path), link.state
                if url.path == "/state":
                    return self.reply(200, json.dumps(link.describe(s)).encode())
                if url.path == "/art" and s.art is not None:
                    try:
                        q = parse_qs(url.query)
                        cols, rows, x, y = (int(q[k][0]) for k in ("cols", "rows", "x", "y"))
                        if not (0 <= x < cols <= 16 and 0 <= y < rows <= 16):
                            raise ValueError
                    except (KeyError, ValueError):
                        return self.reply(400)
                    out = io.BytesIO()
                    art_tile(s.art, cols, rows, x, y).save(out, "PNG")
                    return self.reply(200, out.getvalue(), "image/png")
                self.reply(404)

            def do_POST(self):
                if not self.allowed():
                    return self.reply(403)
                name = self.path.removeprefix("/command/")
                if name == "sonos":         # open the Sonos web app (done on the window's thread)
                    link.want_sonos = True
                    return self.reply(200, b"{}")
                command = link.COMMANDS.get(name)
                if not command:
                    return self.reply(404)
                link.player.send(*command)
                self.reply(200, b"{}")

            def log_message(self, *_):
                pass

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError:
            self.server = None              # another copy is already running
            return
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def describe(s):
        return {"message": s.message, "title": s.title, "artist": s.artist, "playing": s.playing,
                "progress": s.progress(), "volume": s.volume,
                "colors": ["#%02x%02x%02x" % tuple(c) for c in s.palette],
                "art": None if s.art is None else f"{s.title}|{s.artist}|{s.palette}"}


# ---- window ----------------------------------------------------------------
class App:
    BG, FG, DIM = "#101216", "#f2f3f5", "#9aa0aa"

    def __init__(self, player, keyboard, save=True):
        self.player, self.keyboard, self.save = player, keyboard, save
        self.deck = DeckLink(player)
        self.lights, self.art_seen, self.rooms_seen = Lights(), 0, None
        w = self.root = tk.Tk()
        w.title("SonosGlow")
        try:
            w.iconbitmap(default=str(resource("sonosglow.ico")))
            logo = Image.open(resource("logo.png")).convert("RGBA")
            small = Image.open(resource("logo-small.png")).convert("RGBA")    # reads at 16-48 px
            self.icons = [ImageTk.PhotoImage(img.resize((n, n), Image.LANCZOS))
                          for img, n in ((logo, 256), (small, 48), (small, 32), (small, 16))]
            w.iconphoto(True, *self.icons)  # Windows picks the size it needs
        except Exception:
            log_error("Couldn't load the window icon")
        self.caption_for = None
        w.update_idletasks()
        self.set_window_icon()
        self.style_titlebar(DEFAULT_PALETTE[0])
        w.configure(bg=self.BG, padx=18, pady=16)
        w.resizable(False, False)
        w.protocol("WM_DELETE_WINDOW", self.quit)

        top = tk.Frame(w, bg=self.BG)
        top.pack(fill="x")
        self.cover = tk.Label(top, bg="#1b1e25", bd=0)
        self.cover.pack(side="left")
        self.blank = ImageTk.PhotoImage(Image.new("RGB", (96, 96), "#1b1e25"))
        self.cover.configure(image=self.blank)
        text = tk.Frame(top, bg=self.BG, padx=14)
        text.pack(side="left", fill="both", expand=True)
        self.title = self.label(text, 16, self.FG, "bold")
        self.artist = self.label(text, 11, self.DIM)
        self.album = self.label(text, 9, "#6f7580")
        bar = tk.Frame(text, bg=self.BG)
        bar.pack(anchor="w", pady=(8, 0))
        for caption, command, value in (("Prev", "previous", None), ("Play / Pause", "toggle", None),
                                        ("Next", "next", None), ("Vol -", "volume", -VOLUME_STEP),
                                        ("Vol +", "volume", VOLUME_STEP)):
            tk.Button(bar, text=caption, command=lambda c=command, v=value: player.send(c, v),
                      bg="#262a33", fg=self.FG, activebackground="#39404d", activeforeground=self.FG,
                      relief="flat", bd=0, padx=10, pady=4).pack(side="left", padx=(0, 6))
        tk.Button(bar, text="Sonos", command=self.open_sonos, bg="#f2f3f5", fg="#101216",
                  activebackground="#d0d3d8", activeforeground="#101216",
                  relief="flat", bd=0, padx=10, pady=4).pack(side="left", padx=(6, 0))

        self.canvas = tk.Canvas(w, width=COLS * 27 + 16, height=ROWS * 27 + 8,
                                bg="#08090b", highlightthickness=0)
        self.canvas.pack(pady=14)
        self.keys = {}
        for y in range(ROWS):
            for x in range(COLS):
                if self.is_key(x, y):
                    left = 4 + x * 27 + (4 if x > 13 else 0) + (4 if x > 16 else 0)
                    self.keys[x, y] = self.canvas.create_rectangle(
                        left, 5 + y * 27, left + 23, 28 + y * 27, width=0)

        foot = tk.Frame(w, bg=self.BG)
        foot.pack(fill="x")
        self.room = ttk.Combobox(foot, state="readonly", width=20)
        self.room.pack(side="left")
        self.room.bind("<<ComboboxSelected>>", self.change_room)
        tk.Label(foot, text=keyboard.status, bg=self.BG, fg=self.DIM).pack(side="right")
        self.tick()

    def label(self, parent, size, colour, weight="normal"):
        w = tk.Label(parent, bg=self.BG, fg=colour, font=("Segoe UI", size, weight), anchor="w",
                     width=1)
        w.pack(fill="x")
        return w

    @staticmethod
    def is_key(x, y):
        if y == 0:
            return x < 16
        if 14 <= x <= 16:
            return y in (1, 2) or y == 5 or (y == 4 and x == 15)
        if y == 5 and x < 14:
            return x in (0, 1, 2, 10, 11, 12, 13) or 3 <= x <= 9
        return True

    def change_room(self, _):
        self.player.send("room", self.room.get())
        if self.save:
            try:
                CONFIG.write_text(json.dumps({"room": self.room.get()}))
            except OSError:
                pass

    def tick(self):
        try:
            self.draw()
        except Exception:
            log_error("A frame failed; carrying on")
        self.root.after(1000 // FPS, self.tick)

    def open_sonos(self):
        """Opens play.sonos.com as its own app window beside this one, signed in through Edge."""
        import subprocess
        edge = next((p for p in (Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
                                 Path(os.environ.get("ProgramW6432", r"C:\Program Files")))
                     if (p / "Microsoft/Edge/Application/msedge.exe").exists()), None)
        if not edge:
            return
        w = self.root
        x, y = w.winfo_rootx() + w.winfo_width() + 12, max(0, w.winfo_rooty() - 32)
        subprocess.Popen([str(edge / "Microsoft/Edge/Application/msedge.exe"), f"--app={SONOS_URL}",
                          f"--window-position={x},{y}", "--window-size=1200,860"])

    def set_window_icon(self):
        """Tk 9 doesn't pass its icon on to Windows, so hand the .ico to the window directly."""
        if not WINDOWS:
            return
        try:
            user32 = ctypes.windll.user32
            user32.LoadImageW.restype = ctypes.c_void_p
            user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
            hwnd = user32.GetParent(self.root.winfo_id())
            ico = str(resource("sonosglow.ico"))
            for which, size in ((0, 16), (1, 32)):     # ICON_SMALL (title bar), ICON_BIG (Alt+Tab)
                handle = user32.LoadImageW(None, ico, 1, size, size, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
                if handle:
                    user32.SendMessageW(hwnd, 0x80, which, handle)            # WM_SETICON
        except (AttributeError, OSError):
            pass

    def style_titlebar(self, colour):
        """Dark title bar on Windows 11, tinted with the album colour, with a glowing border."""
        if not WINDOWS:
            return
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            dwm = ctypes.windll.dwmapi
            def put(attr, value):
                v = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
            ref = lambda c: int(c[0]) | int(c[1]) << 8 | int(c[2]) << 16     # COLORREF is 0x00BBGGRR
            put(20, 1)                                                     # dark mode (Windows 10 too)
            put(35, ref(mix((16, 18, 22), colour, 0.18)))                  # caption colour (Windows 11)
            put(36, ref((242, 243, 245)))                                  # caption text
            put(34, ref(colour))                                           # window border
        except (AttributeError, OSError):
            pass                        # older Windows: keep the normal title bar

    def draw(self):
        if self.deck.want_sonos:
            self.deck.want_sonos = False
            self.open_sonos()
        s = self.deck.state = self.player.state
        grid = self.lights.frame(s, time.monotonic(), self.player.poked)
        self.keyboard.show(grid)
        for (x, y), item in self.keys.items():
            self.canvas.itemconfigure(item, fill="#%02x%02x%02x" % grid[y][x])
        self.title.configure(text=s.message or s.title)
        self.artist.configure(text=s.artist)
        self.album.configure(text="  ·  ".join(x for x in (s.album, s.station) if x and x != s.title))
        caption = tuple(s.palette[0]) if not s.message else DEFAULT_PALETTE[0]
        if caption != self.caption_for:     # new song: re-tint the title bar
            self.caption_for = caption
            self.style_titlebar(caption)
        key = None if s.art is None else (s.title, s.artist, s.art.size)
        if key != self.art_seen:
            self.art_seen = key
            self.photo = ImageTk.PhotoImage(s.art.resize((96, 96))) if s.art else self.blank
            self.cover.configure(image=self.photo)
        rooms = sorted(self.player.rooms)
        if rooms != self.rooms_seen:
            self.rooms_seen = rooms
            self.room.configure(values=rooms)
        if s.room and self.room.get() != s.room and self.player.wanted == s.room:
            self.room.set(s.room)

    def quit(self):
        self.keyboard.close()
        self.root.destroy()


def log_error(what):
    import traceback
    text = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {what}\n{traceback.format_exc()}\n"
    print(text, file=sys.stderr)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass


def main():
    import faulthandler
    try:
        faulthandler.enable(open(LOG, "a", encoding="utf-8"))   # hard crashes inside a DLL
    except OSError:
        pass
    threading.excepthook = lambda a: log_error(f"Thread {a.thread.name} stopped")
    p = argparse.ArgumentParser()
    p.add_argument("--demo", action="store_true")
    p.add_argument("--ip")
    p.add_argument("--room")
    p.add_argument("--dll", help="path to the Logitech LED SDK DLL")
    a = p.parse_args()
    room = a.room
    if not room:
        try:
            room = json.loads(CONFIG.read_text())["room"]
        except (OSError, ValueError, KeyError):
            pass
    player = DemoPlayer() if a.demo else SonosPlayer(a.ip, room)
    player.start()
    if WINDOWS:
        threading.Thread(target=listen_hotkeys, args=(player,), daemon=True).start()
    app = App(player, Keyboard(a.dll), save=not a.demo)
    app.root.report_callback_exception = lambda *e: log_error("Window error")
    try:
        app.root.mainloop()
    except Exception:
        log_error("SonosGlow stopped")
        raise


if __name__ == "__main__":
    main()
