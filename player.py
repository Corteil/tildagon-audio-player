"""Plays a source (source.py) on the stereo I2S amps on a hexpansion port.

    p = Player(port)
    p.play(src)          start a track (the old one is cut off)
    p.pump()             call often (the app's background task, ~every 20 ms):
                         decodes and writes up to LEAD_MS ahead of what's playing
    p.pause() / p.resume()
    p.position()         seconds of the track heard so far
    p.finished           the track has played to its end
    p.volume = 0..11     (0 is mute)
    p.peaks()            (left, right) loudness of what's playing now, 0..1

The amps are two MAX98357As, one set to the left channel and one to the right,
on the port's HS1 = BCLK, HS2 = LRC, HS3 = DIN (as Ace Commander's
i2s_sound.py and BadgeRadio).

Nothing waits for the amps: writes only go out while less than LEAD_MS is
queued, so the I2S buffer (IBUF, bigger than LEAD_MS of 48 kHz stereo) never
fills and write() returns at once. A frame the badge takes longer than
LEAD_MS over (a big redraw, a garbage collection) is a gap in the sound.
"""
try:
    from time import ticks_ms, ticks_diff, ticks_add
except ImportError:         # a PC (the tests)
    import time as _time

    def ticks_ms():
        return int(_time.monotonic() * 1000)

    def ticks_diff(a, b):
        return a - b

    def ticks_add(a, b):
        return a + b

LEAD_MS = 350
IBUF = 80000            # bytes: 416 ms of 48 kHz 16-bit stereo
I2S_ID = 0
PORT = 2
# volume 0..11 -> gain/256: 8 is as recorded, 9-11 boost quiet recordings (loud
# parts clip), below 8 about 2 dB a step
GAIN = (0, 20, 40, 64, 90, 128, 161, 203, 256, 322, 406, 512)
VOLUME = 6
MAX_WRITES = 12         # frames written in one pump at most, so a pump never takes long


def open_i2s(port, rate):
    from machine import I2S
    from system.hexpansion.config import HexpansionConfig
    pins = HexpansionConfig(port).pin
    sck, ws, sd = pins[0], pins[1], pins[2]
    try:        # open small and close first (as BadgeRadio does): clears what a crash left
        I2S(I2S_ID, sck=sck, ws=ws, sd=sd, mode=I2S.TX, bits=16, format=I2S.STEREO,
            rate=rate, ibuf=2048).deinit()
    except Exception:
        pass
    return I2S(I2S_ID, sck=sck, ws=ws, sd=sd, mode=I2S.TX, bits=16, format=I2S.STEREO,
               rate=rate, ibuf=IBUF)


class Player:
    def __init__(self, port=PORT, opener=open_i2s):
        self.port = port
        self._open = opener
        self.i2s = None
        self.rate = 0
        self.src = None
        self.playing = False
        self.finished = False
        self.volume = VOLUME
        self.error = None        # why the amp wouldn't open, if it didn't
        self._t0 = 0             # when sample 0 of this run (since play/resume) went out
        self._written = 0        # samples per channel written since then
        self._base = 0.0         # track seconds at the start of this run
        self._levels = []        # (sample count, left, right) of what was written, oldest first
        self.gaps = 0            # times it ran dry (for the debug line)
        self._paused_at = 0.0    # track seconds where it stopped

    # ---- the amp ---------------------------------------------------------

    def _amp(self, rate):
        if self.i2s is not None and rate == self.rate:
            return True
        self.close_amp()
        try:
            self.i2s = self._open(self.port, rate)
            self.rate = rate
            self.error = None
            return True
        except Exception as e:
            print("audioplayer: I2S on port %s failed: %r" % (self.port, e))
            self.error = "No amp on port %s" % self.port
            self.i2s = None
            return False

    def close_amp(self):
        if self.i2s is not None:
            try:
                self.i2s.deinit()
            except Exception:
                pass
            self.i2s = None
            self.rate = 0

    def set_port(self, port):
        if port != self.port:
            self.close_amp()
            self.port = port

    # ---- tracks ----------------------------------------------------------

    def play(self, src):
        """Start src from where it is (normally its beginning)."""
        if self.src is not None and self.src is not src:
            self.src.close()
        self.src = src
        self.finished = False
        self._levels = []
        self._paused_at = src.position()
        # a new run: the amp is closed and reopened, which drops what was queued
        self.close_amp()
        self._run(src.position())

    def _run(self, at):
        self._base = at
        self._written = 0
        self._levels = []
        self.playing = self._amp(self.src.rate)
        self._t0 = ticks_ms()

    def stop(self):
        self.playing = False
        self.close_amp()
        if self.src is not None:
            self.src.close()
            self.src = None
        self._levels = []

    def pause(self):
        if not self.playing:
            return
        at = self.position()
        self.playing = False
        self.close_amp()            # stops the sound at once
        self._levels = []
        self._paused_at = at

    def resume(self):
        if self.playing or self.src is None or self.finished:
            return
        at = self._paused_at
        self.src.seek(at)           # what was queued but not heard is played again
        self._run(at)

    def seek(self, seconds):
        if self.src is None:
            return
        seconds = max(0.0, seconds)
        if self.src.duration:
            seconds = min(seconds, max(0.0, self.src.duration - 0.5))
        was = self.playing
        self.close_amp()
        self.src.seek(seconds)
        self.finished = False
        if was:
            self._run(seconds)
        else:
            self._paused_at = seconds

    # ---- running ---------------------------------------------------------

    def _played_ms(self, now):
        return ticks_diff(now, self._t0)

    def pump(self):
        """Top the amp up. Returns True while there is sound to come."""
        if not self.playing or self.src is None:
            return False
        now = ticks_ms()
        rate = self.rate
        el = self._played_ms(now)
        wrote_ms = self._written * 1000 // rate
        if el > wrote_ms + 30 and self._written:
            # we fell behind (a long frame): it went quiet; carry on from here
            self.gaps += 1
            self._t0 = ticks_add(now, -wrote_ms)
            el = wrote_ms
        gain = GAIN[max(0, min(11, self.volume))]
        n = 0
        src = self.src
        while wrote_ms < el + LEAD_MS and n < MAX_WRITES:
            s = src.read(gain)
            if not s:
                if el >= wrote_ms:      # everything written has been heard
                    self.finished = True
                    self.playing = False
                    self.close_amp()
                    return False
                return True
            if self.i2s is not None:
                self.i2s.write(memoryview(src.out)[:s * 4])
            self._written += s
            self._levels.append((self._written, src.peak_l, src.peak_r))
            wrote_ms = self._written * 1000 // rate
            n += 1
        return True

    def position(self):
        if self.src is None:
            return 0.0
        if self.finished:
            return self.src.duration or self.src.position()
        if not self.playing or not self.rate:
            return self._paused_at
        el = self._played_ms(ticks_ms())
        heard = min(self._written, el * self.rate // 1000)
        return self._base + heard / self.rate

    def peaks(self):
        """Loudness (left, right), 0..1, of the frame being heard now."""
        if not self.playing or not self._levels:
            return (0.0, 0.0)
        heard = self._played_ms(ticks_ms()) * self.rate // 1000
        lv = self._levels
        while len(lv) > 1 and lv[0][0] < heard:
            lv.pop(0)
        _, l, r = lv[0]
        return (l / 32767, r / 32767)
