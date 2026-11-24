"""PC tests for the audio player: python3 tests/test_player.py

Fakes the badge firmware (app, buttons, eventbus), the SD card (a temp folder),
the amp (records what's written) and the clock. The MP3 decoder is the real C
code built for this machine (natmod/test/make_host.py); imgtool is Pillow.
Needs ffmpeg (to make test files) and Pillow.
"""
import os, sys, types, struct, shutil, subprocess, tempfile, importlib.util, io

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NATTEST = os.path.join(REPO, "natmod", "test")
if not os.path.exists(os.path.join(NATTEST, "host_mp3.so")):
    subprocess.run([sys.executable, os.path.join(NATTEST, "make_host.py")], check=True)
sys.path.insert(0, NATTEST)            # _mp3 stand-in


def mod(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m
    return m


# ---- fake firmware ---------------------------------------------------------
class FakeApp:
    def __init__(self):
        self.overlays = []
        self.minimised = self.terminated = False
    def minimise(self):
        self.minimised = True
    def terminate(self):
        self.terminated = True
    def draw_overlays(self, ctx):
        pass


class Ev:
    def __init__(self, button):
        self.button = button
class DownEvent(Ev): pass
class UpEvent(Ev): pass


class Bus:
    def __init__(self):
        self.h = {}
        self.emitted = []
    def on(self, ev, fn, owner):
        self.h.setdefault(ev, []).append(fn)
    def remove(self, ev, fn, owner):
        self.h[ev] = [f for f in self.h.get(ev, []) if f != fn]
    def emit(self, ev):
        self.emitted.append(type(ev).__name__)
        for f in list(self.h.get(type(ev), [])):
            f(ev)


bus = Bus()
BT = {k: k.lower() for k in ("UP", "DOWN", "LEFT", "RIGHT", "CONFIRM", "CANCEL")}


class Buttons:
    def __init__(self, owner):
        self.buttons, self._already = {}, set()
        bus.on(DownEvent, self._d, owner)
        bus.on(UpEvent, self._u, owner)
    def _d(self, ev):
        self.buttons[ev.button] = True
    def _u(self, ev):
        self.buttons[ev.button] = False
        self._already.discard(ev.button)
    def get(self, t):
        return self.buttons.get(t, False)
    def pressed(self, t):
        if self.get(t) and t not in self._already:
            self._already.add(t)
            return True
        if not self.get(t):
            self._already.discard(t)
        return False
    def clear(self):
        self.buttons.clear(); self._already.clear()


class Leds(dict):
    writes = 0
    def write(self):
        Leds.writes += 1


class OS:
    leds = Leds()
    def set_led_power(self, on):
        pass


class PatternDisable: pass
class PatternEnable: pass


mod("app", App=FakeApp)
mod("system"); mod("system.eventbus", eventbus=bus)
mod("system.patterndisplay"); mod("system.patterndisplay.events", PatternDisable=PatternDisable, PatternEnable=PatternEnable)
mod("tildagonos", tildagonos=OS())
mod("events"); mod("events.input", Buttons=Buttons, ButtonDownEvent=DownEvent, ButtonUpEvent=UpEvent, BUTTON_TYPES=BT)
mod("async_helpers", sleep_ms=None)


# imgtool stand-in (Pillow)
def _resize(src, dst, mx, quality=85):
    from PIL import Image
    im = Image.open(src).convert("RGB")
    im.thumbnail((mx, mx))
    im.save(dst, "JPEG", quality=quality)
    return im.size


def _size(path):
    from PIL import Image
    return Image.open(path).size




# ---- the package -----------------------------------------------------------
spec = importlib.util.spec_from_file_location("audioplayer", REPO + "/__init__.py", submodule_search_locations=[REPO])
pkg = importlib.util.module_from_spec(spec)
sys.modules["audioplayer"] = pkg
spec.loader.exec_module(pkg)
import audioplayer.app as A
import audioplayer.player as P
import audioplayer.source as S
import audioplayer.library as L
import audioplayer.art as ART
import audioplayer.tags as T

assert S.mp3_ok, "the _mp3 stand-in should load"

# clock
NOW = [1000]
P.ticks_ms = A.ticks_ms = lambda: NOW[0]


class Amp:
    def __init__(self, port, rate):
        self.port, self.rate = port, rate
        self.data = bytearray()
        self.open = True
    def write(self, b):
        assert self.open
        self.data += bytes(b)
        return len(b)
    def deinit(self):
        self.open = False


AMPS = []


def opener(port, rate):
    if port == 5:
        raise OSError("no amp")
    a = Amp(port, rate)
    AMPS.append(a)
    return a


# ---- test files on a fake card ---------------------------------------------
TMP = tempfile.mkdtemp()
CARD = TMP + "/sdcard"
MUSIC = CARD + "/Music"
ALB = MUSIC + "/EMF Live"
os.makedirs(ALB)
os.makedirs(MUSIC + "/Loose")
os.makedirs(MUSIC + "/Empty")
FLASH = TMP + "/flash"
os.makedirs(FLASH)
A.SETTINGS = FLASH + "/settings.txt"


def ff(*args):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y"] + list(args), check=True)


ff("-f", "lavfi", "-i", "testsrc2=size=500x500:duration=1", "-frames:v", "1", TMP + "/cover.jpg")
for i, (freq, secs) in enumerate(((440, 3), (550, 2), (660, 2)), 1):
    ff("-f", "lavfi", "-i", "sine=frequency=%d:duration=%d" % (freq, secs), "-i", TMP + "/cover.jpg",
       "-map", "0", "-map", "1", "-ac", "2", "-b:a", "128k", "-c:v", "copy", "-id3v2_version", "3",
       "-metadata", "title=Song %d" % i, "-metadata", "artist=The Badgers", "-metadata", "album=EMF Live",
       "-metadata:s:v", "comment=Cover (front)", "%s/%02d song.mp3" % (ALB, i))
ff("-f", "lavfi", "-i", "sine=frequency=300:duration=1", "-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le", MUSIC + "/Loose/beep.wav")
ff("-f", "lavfi", "-i", "testsrc2=size=300x200:duration=1", "-frames:v", "1", MUSIC + "/Loose/folder.jpg")
open(MUSIC + "/Loose/broken.mp3", "wb").write(b"not an mp3 at all" * 50)
open(MUSIC + "/Loose/notes.txt", "w").write("hi")
L.mounts = lambda: [CARD]
L.mount = lambda port: True

fails = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


# ---- tags and art ----------------------------------------------------------
t = T.read(ALB + "/01 song.mp3")
check(t.get("title") == "Song 1" and t.get("artist") == "The Badgers" and "art" in t, "tags: title, artist, cover")
a = ART.find(ALB + "/01 song.mp3", t)
check(a is not None and (a[1], a[2]) == (120, 120) and os.path.exists(a[0]), "art: embedded cover shrunk to 120 px")
from PIL import Image
im = Image.open(a[0])
check(im.format == "PNG" and im.size == (120, 120), "art: the cache file is a 120 px PNG Pillow can read")
px = im.convert("RGB").getpixel((60, 60))
ref = Image.open(TMP + "/cover.jpg").convert("RGB").resize((120, 120)).getpixel((60, 60))
check(all(abs(x - y) < 40 for x, y in zip(px, ref)), "art: looks like the cover (%s vs %s)" % (px, ref))
a2 = ART.find(ALB + "/02 song.mp3", T.read(ALB + "/02 song.mp3"))
check(a2 and a2[0] == a[0], "art: same cover shared by an album's tracks")
check(len(os.listdir(ALB + "/.art")) == 1, "art: one cache file, no leftovers")
a3 = ART.find(MUSIC + "/Loose/beep.wav", {})
check(a3 is not None and a3[1] == 120 and a3[2] == 120 and a3[0].endswith(".png"), "art: folder.jpg cropped square to a PNG")
check(ART.find(MUSIC + "/Empty/x.mp3", {}) is None, "art: none for a folder without pictures")
os.makedirs(MUSIC + "/Pngs")
ff("-f", "lavfi", "-i", "testsrc2=size=64x64:duration=1", "-frames:v", "1", MUSIC + "/Pngs/cover.png")
a4 = ART.find(MUSIC + "/Pngs/x.mp3", {})
check(a4 and a4[0].endswith("/Pngs/cover.png"), "art: a small PNG cover is drawn as it is")
os.makedirs(MUSIC + "/BigPng")
ff("-f", "lavfi", "-i", "testsrc2=size=800x800:duration=1", "-frames:v", "1", MUSIC + "/BigPng/cover.png")
check(ART.find(MUSIC + "/BigPng/x.mp3", {}) is None, "art: a big PNG cover is left out")
shutil.rmtree(MUSIC + "/Pngs"); shutil.rmtree(MUSIC + "/BigPng")

# ---- library -----------------------------------------------------------------
dirs, tracks = L.listing(MUSIC + "/Loose")
check(tracks == ["beep.wav", "broken.mp3"] and dirs == [], "library: only playable files, dot-folders hidden")
check(L.roots() == [MUSIC], "library: Music folder is the root")
check(len(list(L.walk_tracks(MUSIC))) == 5, "library: walk finds every track")

# ---- player ------------------------------------------------------------------
pl = P.Player(2, opener)
src = S.open_source(ALB + "/01 song.mp3")
pl.play(src)
check(pl.playing and AMPS[-1].rate == 44100, "player: opens the amp at the file's rate")
for _ in range(5):
    pl.pump()
amp = AMPS[-1]
ahead = len(amp.data) / 4 / 44100 * 1000
check(P.LEAD_MS <= ahead <= P.LEAD_MS + 60, "player: writes LEAD_MS ahead (%.0f ms)" % ahead)
n0 = len(amp.data)
pl.pump()
check(len(amp.data) == n0, "player: nothing more until time passes")
NOW[0] += 100
pl.pump()
check(len(amp.data) > n0, "player: tops up as it plays")
check(abs(pl.position() - 0.1) < 0.03, "player: position follows the clock (%.3f)" % pl.position())
pl.pause()
check(not amp.open and not pl.playing, "player: pause closes the amp at once")
pos = pl.position()
NOW[0] += 5000
check(pl.position() == pos, "player: position held while paused")
pl.resume()
check(pl.playing and AMPS[-1] is not amp and abs(pl.src.position() - pos) < 0.2, "player: resume carries on from there")
for _ in range(400):
    NOW[0] += 20
    pl.pump()
    if pl.finished:
        break
check(pl.finished and not pl.playing, "player: finishes at the end of the track")
total = sum(len(x.data) for x in AMPS[-2:]) / 4 / 44100
check(2.9 < total < 3.5, "player: about the whole track was written (%.2f s)" % total)
pl.stop()

# volume
src = S.open_source(ALB + "/02 song.mp3")
pl.volume = 11
pl.play(src)
pl.pump()
loud = max(abs(v) for v in struct.unpack("<%dh" % (len(AMPS[-1].data) // 2), AMPS[-1].data))
pl.stop()
src = S.open_source(ALB + "/02 song.mp3")
pl.volume = 3
pl.play(src)
pl.pump()
quiet = max(abs(v) for v in struct.unpack("<%dh" % (len(AMPS[-1].data) // 2), AMPS[-1].data))
check(quiet < loud * 0.2 and quiet > 0, "player: volume scales the sound (%d vs %d)" % (quiet, loud))
pl.volume = 0
NOW[0] += 100
before = len(AMPS[-1].data)
pl.pump()
tail = AMPS[-1].data[before:]
check(tail and max(tail) == 0, "player: volume 0 is silence")
pl.stop()

# mono WAV comes out as stereo
src = S.open_source(MUSIC + "/Loose/beep.wav")
pl.volume = 11
pl.play(src)
pl.pump()
d = struct.unpack("<%dh" % (len(AMPS[-1].data) // 2), AMPS[-1].data)
check(AMPS[-1].rate == 22050 and d[0::2] == d[1::2] and max(d) > 1000, "player: mono WAV on both channels at 22050")
pl.stop()

# no amp
pl2 = P.Player(5, opener)
pl2.play(S.open_source(MUSIC + "/Loose/beep.wav"))
check(not pl2.playing and pl2.error, "player: says when the amp won't open")
pl2.stop()

# ---- the app -------------------------------------------------------------------
P.open_i2s = opener
A.player.open_i2s = opener
P.Player.__init__.__defaults__ = (P.PORT, opener)


class Ctx:
    CENTER = MIDDLE = 0
    def __init__(self):
        self.texts, self.images = [], []
        self.font_size = 10
    def __getattr__(self, n):
        return lambda *a, **k: self
    def text(self, s):
        self.texts.append(s); return self
    def image(self, *a):
        self.images.append(a); return self
    def text_width(self, s):
        return len(s) * self.font_size * 0.55


def press(app, k, frames=1):
    bus.emit(DownEvent(BT[k]))
    for _ in range(frames):
        NOW[0] += 20
        app.update(20)
        app.tick()
    bus.emit(UpEvent(BT[k]))
    NOW[0] += 20
    app.update(20)
    app.tick()


def screen(app):
    c = Ctx()
    app.draw(c)
    return c


app = A.AudioPlayerApp()
c = screen(app)
check("Settings" in c.texts and "EMF Live/" in c.texts and "Loose/" in c.texts, "app: lists the Music folder")
names = [n for k, n in app.entries]
press(app, "DOWN")
press(app, "CONFIRM")                     # EMF Live
check(app.folder == ALB, "app: CONFIRM opens a folder")
check([k for k, _ in app.entries][:2] == ["all", "track"], "app: Play all first, then tracks")
press(app, "DOWN")
press(app, "DOWN")                        # 02 song
press(app, "CONFIRM")
check(app.state == "now" and app.track.endswith("02 song.mp3") and app.player.playing, "app: plays from the chosen track")
c = screen(app)
check("Song 2" in c.texts and "The Badgers" in c.texts and c.images, "app: now playing shows names and the art")
check(AMPS[-1].rate == 44100 and AMPS[-1].port == 2, "app: stereo amp on port 2")
press(app, "UP")
check(app.volume == P.VOLUME + 1 and app.player.volume == app.volume, "app: UP is louder")
for _ in range(200):
    NOW[0] += 20
    app.update(20)
    app.tick()
check(app.track.endswith("03 song.mp3"), "app: goes on to the next track")
check("PatternDisable" in bus.emitted and Leds.writes > 0, "app: LED meter on while playing")
press(app, "CONFIRM")
check(not app.player.playing, "app: CONFIRM pauses")
check("PatternEnable" in bus.emitted, "app: LEDs given back when paused")
press(app, "CONFIRM")
check(app.player.playing, "app: CONFIRM plays again")
app.qpos = 2
app._start()                              # 03 song, at its start
press(app, "LEFT")                        # tap: start of track / previous
check(app.track.endswith("02 song.mp3"), "app: LEFT tap goes back a track")
press(app, "RIGHT", frames=60)            # held 1.2 s: seeks, doesn't skip
check(app.track.endswith("02 song.mp3") and app.player.position() > 1.0, "app: RIGHT held seeks forward (%.1f s)" % app.player.position())
press(app, "RIGHT")
check(app.track.endswith("03 song.mp3"), "app: RIGHT tap is the next track")
press(app, "CANCEL")
check(app.state == "browse" and app.entries[app.sel][1] == "03 song.mp3", "app: CANCEL back to the list, on the track")
press(app, "CANCEL")
check(app.folder == MUSIC and app.entries[0][0] == "now", "app: up a folder; Now playing at the top")
press(app, "CANCEL")
check(app.minimised and app.player.playing, "app: CANCEL at the top leaves the app, still playing")

# repeat off ends the queue
app.repeat = "off"
for _ in range(400):
    NOW[0] += 20
    app.tick()
check(app.track is None and app.player.src is None, "app: repeat off stops after the last track")

# a broken file is skipped
app.minimised = False
app.repeat = "all"
app._enter(MUSIC + "/Loose")
i = [n for k, n in app.entries].index("broken.mp3")
app.sel = i
press(app, "CONFIRM")
check(app.track.endswith("beep.wav") or app.toast, "app: a broken file is skipped (%s)" % app.track)

# names that aren't UTF-8 (the badge's FAT gives code page 437 bytes: "÷" is 0xF6, "é" 0x82)
import audioplayer.names as N
ED = MUSIC.encode() + b"/Ed Sheeran"
os.makedirs(ED + b"/\xf6")
shutil.copy(ALB + "/01 song.mp3", ED + b"/\xf6/01 Caf\x82.mp3")
shutil.copy(ALB + "/02 song.mp3", ED + b"/\xf6/02 Plain.mp3")
check(N.show(b"\xf6") == "÷" and N.show(b"Caf\x82") == "Café", "names: code page 437 shown right")
app.player.stop()
app.state = "browse"
app._enter(MUSIC + "/Ed Sheeran")
check([n for k, n in app.entries if k == "dir"] == [b"\xf6"], "names: folder with a ÷ is listed (as bytes)")
c = screen(app)
check("÷/" in c.texts, "names: and shown as ÷/")
app.sel = [n for k, n in app.entries].index(b"\xf6")
press(app, "CONFIRM")
check(app.folder == ED + b"/\xf6" and [n for k, n in app.entries if k == "track"] == [b"01 Caf\x82.mp3", "02 Plain.mp3"],
      "names: opens it; tracks with and without odd names")
c = screen(app)
check("01 Café" in c.texts and "02 Plain" in c.texts, "names: track names shown")
app.sel = [n for k, n in app.entries].index(b"01 Caf\x82.mp3")
press(app, "CONFIRM")
check(app.player.playing and app.track == ED + b"/\xf6/01 Caf\x82.mp3" and app.cover, "names: plays it, with art")
check(isinstance(app.cover[0], str) and app.cover[0].startswith(CARD + "/.art/d") and os.path.exists(app.cover[0]),
      "names: its art has a str path (ctx.image won't take bytes): %s" % (app.cover[0],))
c = screen(app)
check("Song 1" in c.texts, "names: now playing works")
press(app, "RIGHT")
check(app.track == ED + b"/\xf6/02 Plain.mp3", "names: next track in that folder")
press(app, "CANCEL")
check(app.state == "browse" and app.entries[app.sel][1] == "02 Plain.mp3", "names: back to the list, on the track")
app._save()
check("folder=" not in open(A.SETTINGS).read() or "Ed Sheeran" not in open(A.SETTINGS).read(), "names: a bytes folder isn't saved")
check(len(list(L.walk_tracks(MUSIC))) == 7, "names: walk finds them too")

# settings
app.player.stop()
app.state = "browse"
app._enter(MUSIC)
app.sel = [k for k, n in app.entries].index("settings")
press(app, "CONFIRM")
check(app.state == "settings", "app: Settings opens")
app.srow = app.SROWS.index("Shuffle")
press(app, "RIGHT")
check(app.shuffle, "app: shuffle on")
app.srow = app.SROWS.index("Make album art")
bus.emit(DownEvent(BT["CONFIRM"]))
app.update(20)
check(app.busy, "app: album art job shows a message first")
bus.emit(UpEvent(BT["CONFIRM"]))
app.update(20)
check(not app.busy and "Art for" in (app.toast or ""), "app: album art made (%s)" % app.toast)
saved = open(A.SETTINGS).read()
check("shuffle=1" in saved and "volume=%d" % app.volume in saved, "app: settings saved")
app2 = A.AudioPlayerApp()
check(app2.shuffle and app2.volume == app.volume, "app: settings come back")
app.srow = app.SROWS.index("Stop and exit")
press(app, "CONFIRM")
check(app.terminated and app.player.src is None, "app: Stop and exit")

shutil.rmtree(TMP)
print("ALL PASSED" if not fails else "%d FAILED" % len(fails))
sys.exit(1 if fails else 0)
