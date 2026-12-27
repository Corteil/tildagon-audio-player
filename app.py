"""Audio Player for the Tildagon: MP3 and WAV from the SD hexpansion, on a
stereo I2S amp (two MAX98357As) on a hexpansion port, with album art.

Screens
  browse    folders and tracks on the card. UP/DOWN move, CONFIRM opens a folder
            or plays from that track, CANCEL goes up (at the top: leaves the app,
            the music keeps playing), RIGHT shows what's playing.
  now       album art, names, time. CONFIRM play/pause, LEFT/RIGHT previous/next
            (held: rewind/fast forward), UP/DOWN volume, CANCEL back to the list.
  settings  volume, shuffle, repeat, LED meter, sound port, SD slot, album art.

Playing happens in background_task, which the badge runs even when the app
is not on screen, so music carries on while you use other apps.
"""
import app
import random

try:
    from . import source, player, library, tags, art
    from .inputs import Inputs
    from .names import join, split, show
except ImportError:
    import source, player, library, tags, art
    from inputs import Inputs
    from names import join, split, show

try:
    from time import ticks_ms, ticks_diff
    from asyncio import sleep_ms    # the firmware's async_helpers doesn't have it everywhere
except ImportError:         # the PC tests
    import time as _time

    def ticks_ms():
        return int(_time.monotonic() * 1000)

    def ticks_diff(a, b):
        return a - b
    sleep_ms = None

try:
    from system.eventbus import eventbus
    from tildagonos import tildagonos
    from system.patterndisplay.events import PatternDisable, PatternEnable
except ImportError:
    tildagonos = None

SETTINGS = "/audioplayer_settings.txt"   # in the badge's flash
PUMP_MS = 15            # background task period
REDRAW_MS = 100         # the now-playing screen is redrawn this often (for the meters)
SEEK_S = 10             # a held LEFT/RIGHT jumps this far each repeat
ROWS = 7                # list rows on screen
REPEATS = ("off", "all", "one")
PORTS = (1, 2, 3, 4, 5, 6)
LED_LEVEL = 60          # brightest an LED meter light gets (0-255)
# The ring LEDs used as meters, bottom to top. Measured from a photo of the badge
# (2026-11-24): the ring is turned ~16 degrees from the screen (LED 1 at ~16
# degrees past 12, then every 30 clockwise), so the mirror pairs are 5/8, 4/9,
# 3/10, 2/11 (LED 2 at ~46 degrees, LED 11 at ~315). Not 7-10: that side sat
# one LED lower.
LED_RIGHT = (5, 4, 3, 2)
LED_LEFT = (8, 9, 10, 11)
# the screen segment (0 = bottom of 12) each pair copies: lit with it, its colour
# (green 0-7, yellow 8-10, red 11, as _vu_colour)
LED_SEGS = (2, 5, 8, 11)
VU_MS = 60              # meters (screen and LEDs) updated this often
# the on-screen meters (degrees, clockwise from 3 o'clock, as ctx.arc): right
# side from 5 o'clock (60) up to 2 o'clock (-30), the left mirrored (7 to 10)
VU_BOTTOM, VU_TOP = 60, -30
VU_SEGS = 12
VU_RADIUS = 106         # inside the progress ring (116)
VU_WIDTH = 7
VU_DB = 40              # the meters show the top 40 dB
VU_FALL = 0.08          # how far a meter drops each update (VU_MS)
DEBUG = False


def _fmt(s):
    s = int(s)
    return "%d:%02d" % (s // 60, s % 60)


def _stem(name):
    """A file name without its extension, as a str for the screen."""
    n = show(name)
    return n.rpartition(".")[0] or n


class AudioPlayerApp(app.App):
    def __init__(self):
        super().__init__()
        self.inputs = Inputs(self)
        s = self._load()
        self.volume = self._int(s, "volume", player.VOLUME, 0, 11)
        self.sound_port = self._int(s, "sound_port", player.PORT, 1, 6)
        self.sd_port = self._int(s, "sd_port", 4, 1, 6)
        self.shuffle = s.get("shuffle") == "1"
        self.repeat = s.get("repeat", "all") if s.get("repeat") in REPEATS else "all"
        self.leds = s.get("leds", "1") == "1"
        self.last_folder = s.get("folder")
        self.player = player.Player(self.sound_port)
        self.player.volume = self.volume
        self.state = "browse"
        self.queue = []          # track paths
        self.order = []          # play order: indexes into queue
        self.qpos = 0            # where in order
        self.track = None        # path playing
        self.tags = {}
        self.cover = None        # (path, w, h)
        self.note = None         # a message instead of the list (no card ...)
        self.toast = None
        self.toast_ms = 0
        self.redraw = True
        self.since_draw = 0
        self.held = {}           # LEFT/RIGHT held time on the now screen
        self.vu = [0.0, 0.0]     # meter levels shown, left and right
        self.vu_ms = 0
        self.led_places = None   # the LEDs beside the meters (_led_places)
        self.leds_on = False
        self.busy = None         # text while a slow job runs
        self.job = None          # the slow job, run on the next update after busy is drawn
        self.srow = 0
        self.fails = 0           # tracks in a row that wouldn't open
        self._open_card()

    # ---- settings ----------------------------------------------------------

    def _load(self):
        d = {}
        try:
            with open(SETTINGS) as f:
                for line in f:
                    k, _, v = line.strip().partition("=")
                    if k:
                        d[k] = v
        except OSError:
            pass
        return d

    @staticmethod
    def _int(d, k, default, lo, hi):
        try:
            return max(lo, min(hi, int(d.get(k, default))))
        except ValueError:
            return default

    def _save(self):
        d = {"volume": self.volume, "sound_port": self.sound_port, "sd_port": self.sd_port,
             "shuffle": "1" if self.shuffle else "0", "repeat": self.repeat,
             "leds": "1" if self.leds else "0"}
        if self.folder and isinstance(self.folder, str):
            d["folder"] = self.folder
        try:
            with open(SETTINGS, "w") as f:
                for k in d:
                    f.write("%s=%s\n" % (k, d[k]))
        except OSError:
            pass

    # ---- the card and the list -------------------------------------------

    def _open_card(self):
        library.mount(self.sd_port)
        self.roots = library.roots()
        self.folder = None
        self.sel = 0
        self.note = None
        if not self.roots:
            self.note = ("No SD card", "Put music on the SD", "hexpansion: Settings", "> SD slot")
            self.entries = [("settings", "Settings")]
            return
        f = self.last_folder
        if f and any(f == r or f.startswith(r + "/") for r in self.roots) and library._isdir(f):
            self._enter(f)
        else:
            self._enter(self.roots[0] if len(self.roots) == 1 else None)

    def _top(self):
        """The top of the list: one card's Music folder, or the list of cards."""
        return self.folder is None or (len(self.roots) == 1 and self.folder == self.roots[0])

    def _enter(self, folder, select=None):
        self.folder = folder
        self.sel = 0
        items = []
        if self._top():
            if self.track:
                items.append(("now", "Now playing"))
            items.append(("settings", "Settings"))
        if folder is None:
            items += [("dir", r) for r in self.roots]
        else:
            dirs, tracks = library.listing(folder)
            items += [("dir", d) for d in dirs]
            if tracks:
                items.append(("all", "Play all (%d)" % len(tracks)))
            items += [("track", t) for t in tracks]
            if not dirs and not tracks:
                items.append(("none", "(no music here)"))
        self.entries = items
        if select is not None:
            for i, (k, n) in enumerate(items):
                if show(n) == show(select):
                    self.sel = i
                    break
        self.redraw = True

    def _up(self):
        if self._top():
            return False
        f = self.folder
        parent, name = split(f)
        if f in self.roots:
            self._enter(None, select=f)
        else:
            self._enter(parent, select=name)
        return True

    def _label(self, kind, name):
        if kind == "dir" and isinstance(name, str) and name.startswith("/"):     # a card: "/sdcard/Music" -> "sdcard/"
            return name.split("/")[1] + "/"
        if kind == "dir":
            return show(name) + "/"
        if kind == "track":
            return _stem(name)
        return name

    # ---- playing ---------------------------------------------------------

    def _play_folder(self, start_name=None):
        dirs, tracks = library.listing(self.folder)
        self.queue = [join(self.folder, t) for t in tracks]
        first = tracks.index(start_name) if start_name in tracks else 0
        self._make_order(first)
        self._save()
        self._start()

    def _make_order(self, first):
        n = len(self.queue)
        self.order = list(range(n))
        if self.shuffle and n > 1:
            rest = [i for i in self.order if i != first]
            for i in range(len(rest) - 1, 0, -1):
                j = random.randint(0, i)
                rest[i], rest[j] = rest[j], rest[i]
            self.order = [first] + rest
            self.qpos = 0
        else:
            self.qpos = first

    def _start(self):
        """Play queue[order[qpos]]: names, art (made now if needed: a short
        pause between tracks is fine), then the sound."""
        if not self.order:
            return
        path = self.queue[self.order[self.qpos]]
        self.track = path
        self.tags = tags.read(path)
        self.cover = art.find(path, self.tags)
        try:
            src = source.open_source(path)
        except Exception as e:
            print("audioplayer: can't play", path, repr(e))
            self.player.stop()
            self.fails += 1
            self._toast("Can't play " + _stem(split(path)[1]))
            if self.fails < len(self.queue):
                self._advance(1, auto=True)
            return
        self.fails = 0
        self.player.set_port(self.sound_port)
        self.player.volume = self.volume
        self.player.play(src)
        if self.player.error:
            self._toast(self.player.error)
        self.state = "now"
        self.redraw = True

    def _advance(self, step, auto=False):
        if not self.order:
            return
        if auto and self.repeat == "one":
            self._start()
            return
        q = self.qpos + step
        if q >= len(self.order) or q < 0:
            if auto and self.repeat == "off":
                self.player.stop()
                self.track = None
                self.cover = None
                self._release_leds()
                self.redraw = True
                return
            if self.shuffle and q >= len(self.order):
                self._make_order(self.order[0])
            q %= len(self.order)
        self.qpos = q
        self._start()

    def _prev(self):
        if self.player.position() > 3:
            self.player.seek(0)
        else:
            self._advance(-1)

    def _toggle(self):
        p = self.player
        if p.src is None:
            if self.order:
                self._start()
            return
        if p.playing:
            p.pause()
            self._release_leds()
        elif p.finished:
            self._start()
        else:
            p.resume()
        self.redraw = True

    def _toast(self, text):
        self.toast = text
        self.toast_ms = 2000
        self.redraw = True

    # ---- the badge's loops -------------------------------------------------

    async def background_task(self):
        while True:
            self.tick()
            await sleep_ms(PUMP_MS)

    def tick(self):
        """Keep the sound going and move on at the end of a track."""
        p = self.player
        if p.src is not None:
            p.pump()
            if p.finished:
                self._advance(1, auto=True)
            else:
                now = ticks_ms()
                if ticks_diff(now, self.vu_ms) >= VU_MS:
                    self.vu_ms = now
                    self._vu_levels()
                    if self.leds and p.playing:
                        self._meter(*self.vu)

    def update(self, delta):
        if self.job:
            job, self.job = self.job, None
            job()
            self.busy = None
            self.inputs.flush()
            self.redraw = True
            return True
        keys = self.inputs.keys(delta)
        for k in keys:
            self.redraw = True
            getattr(self, "_keys_" + self.state)(k)
        if self.state == "now":
            self._holds(delta)
        if self.toast:
            self.toast_ms -= delta
            if self.toast_ms <= 0:
                self.toast = None
                self.redraw = True
        self.since_draw += delta
        if self.state == "now" and self.since_draw >= REDRAW_MS:
            self.redraw = True
        if self.redraw:
            self.redraw = False
            self.since_draw = 0
            return True
        return False

    def _holds(self, delta):
        """LEFT/RIGHT held on the now screen: seek. A tap is previous/next
        (done when it's let go, in _keys_now)."""
        b = self.inputs._buttons
        try:
            from events.input import BUTTON_TYPES
        except ImportError:
            return
        for k, step in (("LEFT", -SEEK_S), ("RIGHT", SEEK_S)):
            down = b.get(BUTTON_TYPES[k])
            h = self.held.get(k)
            if down:
                if h is None:
                    continue
                h += delta
                if h >= 600:
                    self.player.seek(self.player.position() + step)
                    h = 600 - 300           # then every 300 ms
                    self.held[k + "_seeked"] = True
                self.held[k] = h
            elif h is not None:
                del self.held[k]
                if not self.held.pop(k + "_seeked", False):
                    self._advance(1) if k == "RIGHT" else self._prev()

    def _keys_browse(self, k):
        n = len(self.entries)
        if k == "UP":
            self.sel = (self.sel - 1) % n
        elif k == "DOWN":
            self.sel = (self.sel + 1) % n
        elif k == "CANCEL":
            if not self._up():
                self._save()
                self.minimise()
        elif k == "RIGHT" and self.track:
            self.state = "now"
        elif k == "CONFIRM":
            kind, name = self.entries[self.sel]
            if kind == "dir":
                self._enter(name if self.folder is None else join(self.folder, name))
            elif kind == "track":
                self._play_folder(name)
            elif kind == "all":
                self._play_folder()
            elif kind == "now":
                self.state = "now"
            elif kind == "settings":
                self.state = "settings"
                self.srow = 0
        elif k == "NEXT":
            self._advance(1)
        elif k == "PREV":
            self._prev()

    def _keys_now(self, k):
        p = self.player
        if k == "CONFIRM":
            self._toggle()
        elif k in ("LEFT", "RIGHT"):
            if k not in self.held:    # (Inputs repeats a held arrow: ignore the repeats)
                self.held[k] = 0      # acted on when let go, or seeks while held
        elif k == "UP":
            self._volume(1)
        elif k == "DOWN":
            self._volume(-1)
        elif k == "CANCEL":
            self.state = "browse"
            here = self.track and self.folder and split(self.track)[0] == self.folder
            self._enter(self.folder, select=split(self.track)[1] if here else None)
        elif k == "NEXT":
            self._advance(1)
        elif k == "PREV":
            self._prev()

    def _volume(self, d):
        self.volume = max(0, min(11, self.volume + d))
        self.player.volume = self.volume
        self._toast("Muted" if self.volume == 0 else "Volume %d" % self.volume)
        self._save()

    # ---- settings screen -------------------------------------------------

    SROWS = ("Volume", "Shuffle", "Repeat", "LED meter", "Sound port", "SD slot", "Make album art", "Stop and exit")

    def _svalue(self, row):
        if row == "Volume":
            return "mute" if self.volume == 0 else str(self.volume)
        if row == "Shuffle":
            return "on" if self.shuffle else "off"
        if row == "Repeat":
            return self.repeat
        if row == "LED meter":
            return "on" if self.leds else "off"
        if row == "Sound port":
            return str(self.sound_port)
        if row == "SD slot":
            return str(self.sd_port)
        return ""

    def _keys_settings(self, k):
        rows = self.SROWS
        row = rows[self.srow]
        if k == "UP":
            self.srow = (self.srow - 1) % len(rows)
        elif k == "DOWN":
            self.srow = (self.srow + 1) % len(rows)
        elif k == "CANCEL":
            self.state = "browse"
            self._enter(self.folder)
        elif k in ("LEFT", "RIGHT", "CONFIRM"):
            d = -1 if k == "LEFT" else 1
            if row == "Volume":
                self._volume(d)
            elif row == "Shuffle":
                self.shuffle = not self.shuffle
                if self.order:
                    cur = self.order[self.qpos]
                    self._make_order(cur)
                    if not self.shuffle:
                        self.qpos = cur
            elif row == "Repeat":
                self.repeat = REPEATS[(REPEATS.index(self.repeat) + d) % len(REPEATS)]
            elif row == "LED meter":
                self.leds = not self.leds
                if not self.leds:
                    self._release_leds()
            elif row == "Sound port":
                self.sound_port = PORTS[(PORTS.index(self.sound_port) + d) % len(PORTS)]
                self.player.set_port(self.sound_port)
                if self.player.src is not None and self.player.playing:
                    self.player.pause()
                    self.player.resume()
            elif row == "SD slot":
                self.sd_port = PORTS[(PORTS.index(self.sd_port) + d) % len(PORTS)]
                if k == "CONFIRM" or not self.roots:
                    self._save()
                    self.last_folder = None
                    self._open_card()
                    if self.roots:
                        self._toast("Card found")
            elif row == "Make album art" and k == "CONFIRM":
                self._run_job("Making album art...", self._make_art)
            elif row == "Stop and exit" and k == "CONFIRM":
                self._save()
                self.player.stop()
                self._release_leds()
                self.track = None
                self.terminate()
                return
            self._save()

    def _run_job(self, text, fn):
        self.busy = text
        self.job = fn
        self.redraw = True

    def _make_art(self):
        playing = self.player.playing
        if playing:
            self.player.pause()
        n = 0
        for r in self.roots:
            n += art.build_all(r, tags.read)
        if playing:
            self.player.resume()
        self._toast("Art for %d tracks" % n)

    # ---- LEDs --------------------------------------------------------------

    @staticmethod
    def _vu_colour(frac):
        """A meter segment's colour by how far up it is (0 bottom, 1 top)."""
        return (0.2, 0.9, 0.3) if frac < 0.6 else (1, 0.85, 0.2) if frac < 0.85 else (1, 0.25, 0.2)

    @staticmethod
    def _led_places():
        """[(led, side, seg)]: the ring LEDs used as meters, which side (1
        right, -1 left) and the screen segment (0 = bottom) each copies."""
        out = []
        for i, seg in enumerate(LED_SEGS):
            out.append((LED_RIGHT[i], 1, seg))
            out.append((LED_LEFT[i], -1, seg))
        return out

    def _meter(self, l, r):
        """The ring copies the screen's meters: each LED beside a meter shows
        the segment next to it (same level, same colour)."""
        if tildagonos is None:
            return
        try:
            if not self.leds_on:
                eventbus.emit(PatternDisable())
                try:
                    tildagonos.set_led_power(True)
                except Exception:
                    pass
                self.leds_on = True
            leds = tildagonos.leds
            if self.led_places is None:
                self.led_places = self._led_places()
            for led, side, seg in self.led_places:
                level = r if side > 0 else l
                # on exactly when that screen segment is (the screen lights
                # segment i while i < level * VU_SEGS), fading over the last bit
                v = max(0.0, min(1.0, level * VU_SEGS - seg))
                c = self._vu_colour(seg / VU_SEGS)
                leds[led] = (int(c[0] * LED_LEVEL * v), int(c[1] * LED_LEVEL * v), int(c[2] * LED_LEVEL * v))
            leds.write()
        except Exception as e:
            print("audioplayer: LEDs", repr(e))
            self.leds = False

    def _release_leds(self):
        if self.leds_on:
            self.leds_on = False
            try:
                for i in range(1, 13):
                    tildagonos.leds[i] = (0, 0, 0)
                tildagonos.leds.write()
                eventbus.emit(PatternEnable())
            except Exception:
                pass

    # ---- drawing -----------------------------------------------------------

    def _text(self, ctx, text, x, y, size, rgb=(1, 1, 1), width=200):
        ctx.font_size = size
        ctx.text_align = ctx.CENTER
        ctx.text_baseline = ctx.MIDDLE
        text = self._fit(ctx, text, width)
        ctx.rgb(*rgb).move_to(x, y).text(text)

    def _fit(self, ctx, text, width):
        try:
            if ctx.text_width(text) <= width:
                return text
            while len(text) > 1 and ctx.text_width(text + "...") > width:
                text = text[:-1]
            return text + "..."
        except AttributeError:
            n = int(width / (ctx.font_size * 0.55))
            return text if len(text) <= n else text[:max(1, n - 3)] + "..."

    def draw(self, ctx):
        ctx.save()
        ctx.rgb(0, 0, 0).rectangle(-120, -120, 240, 240).fill()
        if self.busy:
            self._text(ctx, self.busy, 0, 0, 16)
            self._text(ctx, "(the music pauses)", 0, 24, 12, (0.6, 0.6, 0.6))
        else:
            getattr(self, "_draw_" + self.state)(ctx)
        if self.toast:
            ctx.rgb(0.1, 0.1, 0.2).rectangle(-90, 82, 180, 26).fill()
            self._text(ctx, self.toast, 0, 95, 14, (1, 0.9, 0.4), 170)
        ctx.restore()
        self.draw_overlays(ctx)

    def _draw_browse(self, ctx):
        title = "Music" if self.folder is None or self._top() else show(split(self.folder)[1])
        self._text(ctx, title, 0, -95, 16, (0.4, 0.8, 1), 130)
        if self.note:
            y = -40
            for line in self.note:
                self._text(ctx, line, 0, y, 14)
                y += 20
        n = len(self.entries)
        first = max(0, min(self.sel - ROWS // 2, n - ROWS))
        y0 = -66 if not self.note else 60
        rows = ROWS if not self.note else 1
        for i in range(first, min(n, first + rows)):
            y = y0 + (i - first) * 22
            kind, name = self.entries[i]
            half = (120 * 120 - y * y) ** 0.5 if abs(y) < 120 else 0
            w = max(40, 2 * half - 30)
            if i == self.sel:
                ctx.rgb(0.15, 0.3, 0.5).rectangle(-w / 2 - 6, y - 10, w + 12, 20).fill()
            playing = kind == "track" and self.folder is not None and self.track == join(self.folder, name)
            rgb = (1, 0.85, 0.3) if playing else (0.7, 0.9, 1) if kind in ("dir", "now", "settings", "all") else (1, 1, 1)
            self._text(ctx, self._label(kind, name), 0, y, 15, rgb, w)
        if n > ROWS and not self.note:
            self._text(ctx, "%d/%d" % (self.sel + 1, n), 0, 98, 11, (0.5, 0.5, 0.5))

    def _draw_now(self, ctx):
        p = self.player
        src = p.src
        t = self.tags
        if self.cover:
            path, w, h = self.cover
            s = min(art.SIZE / w, art.SIZE / h) if w and h else 1
            dw, dh = int(w * s), int(h * s)
            try:
                ctx.image(path, -dw // 2, -88, dw, dh)
            except Exception as e:
                print("audioplayer: art draw failed", path, repr(e))
                self.cover = None
        else:
            ctx.rgb(0.12, 0.12, 0.2).rectangle(-50, -78, 100, 100).fill()
            self._text(ctx, "~", 0, -30, 40, (0.4, 0.4, 0.6))
        name = t.get("title") or (_stem(split(self.track)[1]) if self.track else "Nothing playing")
        self._text(ctx, name, 0, 46, 16, (1, 1, 1), 170)
        who = t.get("artist") or (t.get("album") or "")
        if who:
            self._text(ctx, who, 0, 66, 13, (0.6, 0.8, 1), 180)
        if src is not None:
            pos = p.position()
            dur = src.duration
            state = "||" if not p.playing and not p.finished else ""
            line = "%s%s / %s" % (state + "  " if state else "", _fmt(pos), _fmt(dur)) if dur else _fmt(pos)
            if not self.toast:
                self._text(ctx, line, 0, 86, 13, (0.8, 0.8, 0.8))
            if dur:
                from math import pi
                frac = max(0.0, min(1.0, pos / dur))
                ctx.line_width = 4
                ctx.rgb(0.2, 0.2, 0.25)
                ctx.begin_path()
                ctx.arc(0, 0, 116, 0, 2 * pi, 0)
                ctx.stroke()
                ctx.rgb(0.3, 0.8, 1)
                ctx.begin_path()
                ctx.arc(0, 0, 116, -pi / 2, -pi / 2 + 2 * pi * frac, 0)
                ctx.stroke()
            self._draw_vu(ctx)
            if not self.toast:
                n = len(self.order)
                info = "%d/%d" % (self.qpos + 1, n) if n else ""
                if self.shuffle:
                    info += "  shuffle"
                if self.repeat != "all":
                    info += "  repeat " + self.repeat
                self._text(ctx, info, 0, 104, 10, (0.5, 0.5, 0.5))
        else:
            self._text(ctx, "CONFIRM to play", 0, 86, 12, (0.6, 0.6, 0.6))

    def _vu_levels(self):
        """(left, right) meter levels 0..1: the peaks on a 40 dB scale, rising
        at once and falling back slowly."""
        from math import log10
        new = self.player.peaks() if self.player.playing else (0.0, 0.0)
        out = []
        for i, v in enumerate(new):
            lv = (20 * log10(v) + VU_DB) / VU_DB if v > 0.0001 else 0.0
            lv = max(0.0, min(1.0, lv))
            lv = max(lv, self.vu[i] - VU_FALL)
            out.append(lv)
        self.vu = out
        return out

    def _draw_vu(self, ctx):
        """Two meters along the edge of the screen: the right channel from 5
        o'clock up to 2 o'clock, the left mirrored from 7 up to 10. Segments
        light from the bottom: green, then yellow, then red."""
        from math import pi
        l, r = self.vu
        seg = (VU_TOP - VU_BOTTOM) / VU_SEGS          # degrees per segment (negative: going up)
        ctx.line_width = VU_WIDTH
        for level, side in ((r, 1), (l, -1)):
            lit = level * VU_SEGS
            for i in range(VU_SEGS):
                a0 = VU_BOTTOM + i * seg + seg * 0.12
                a1 = a0 + seg * 0.76
                if side < 0:                          # mirror: angle a -> 180 - a (and it now runs clockwise)
                    a0, a1 = 180 - a0, 180 - a1
                else:
                    a0, a1 = a1, a0                   # arcs are drawn clockwise, from the smaller angle
                if i < lit:
                    c = self._vu_colour(i / VU_SEGS)
                else:
                    c = (0.13, 0.13, 0.16)
                ctx.rgb(*c)
                ctx.begin_path()
                ctx.arc(0, 0, VU_RADIUS, a0 * pi / 180, a1 * pi / 180, 0)
                ctx.stroke()

    def _draw_settings(self, ctx):
        self._text(ctx, "Settings", 0, -95, 16, (0.4, 0.8, 1))
        rows = self.SROWS
        for i, row in enumerate(rows):
            y = -68 + i * 21
            if i == self.srow:
                ctx.rgb(0.15, 0.3, 0.5).rectangle(-95, y - 10, 190, 20).fill()
            v = self._svalue(row)
            self._text(ctx, row + (":  " + v if v else ""), 0, y, 14, (1, 1, 1), 180)
        if not self.toast:
            hint = "OK go" if rows[self.srow] in ("Make album art", "Stop and exit") else "L/R change"
            self._text(ctx, hint, 0, 104, 11, (0.5, 0.5, 0.5))


__app_export__ = AudioPlayerApp
