# Bench test for _mp3.mpy on the badge. Run with mpremote (see tools/badge.py
# bench). Settings are the globals below, which badge.py replaces.
#
# 1. Decode the whole file as fast as it goes: ms of CPU per second of audio,
#    split into card reading and decoding.
# 2. Play PLAY_S seconds through the I2S amp on SOUND_PORT (stereo), topping up
#    to LEAD_MS ahead, and report the worst gap between top-ups.
import gc, os, sys, time
from array import array

MP3 = "/sdcard/Music/bench.mp3"
APP = "/apps/audioplayer"
SD_PORT = 4
SOUND_PORT = 2
PLAY_S = 10
LEAD_MS = 250
IBUF = 65536

def mount_sd():
    try:
        os.listdir("/sdcard")
        return
    except OSError:
        pass
    import vfs
    from machine import SDCard
    from system.hexpansion.config import HexpansionConfig
    c = HexpansionConfig(SD_PORT)
    c.ls_pin[0].init(c.ls_pin[0].OUT)
    c.ls_pin[0].on()
    vfs.mount(SDCard(slot=3, sck=c.pin[2], cs=c.pin[0], mosi=c.pin[1], miso=c.pin[3]), "/sdcard")
    print("mounted SD from port", SD_PORT)

mount_sd()
sys.path.insert(0, APP)
import _mp3
print("MicroPython", sys.implementation.version, "mpy", sys.implementation._mpy)
print("_mp3 STATE", _mp3.STATE, "OUT", _mp3.OUT, "free", gc.mem_free())

INBUF = 8192
state = bytearray(_mp3.STATE)
out = bytearray(_mp3.OUT)
info = array("i", [0] * 6)
buf = bytearray(INBUF)
mv = memoryview(buf)


class Stream:
    """The file through buf: refill() keeps at least 2 KB ahead of start."""
    def __init__(self, path):
        self.f = open(path, "rb")
        self.start = self.end = 0
        self.eof = False
        self.read_us = 0
        self.skip_id3()

    def skip_id3(self):
        h = self.f.read(10)
        if len(h) == 10 and h[:3] == b"ID3":
            size = (h[6] << 21) | (h[7] << 14) | (h[8] << 7) | h[9]
            self.f.seek(10 + size + (10 if h[5] & 0x10 else 0))
            print("ID3v2 tag", size, "bytes skipped")
        else:
            self.f.seek(0)

    def refill(self):
        if self.eof or self.end - self.start >= 2048:
            return
        t = time.ticks_us()
        n = self.end - self.start
        if self.start:
            mv[:n] = mv[self.start:self.end]
        self.start, self.end = 0, n
        got = self.f.readinto(mv[n:])
        if not got:
            self.eof = True
        else:
            self.end += got
        self.read_us += time.ticks_diff(time.ticks_us(), t)

    def frame(self, gain=256):
        """Decode the next frame into out; samples per channel, or 0 at the end."""
        while True:
            self.refill()
            if self.end <= self.start:
                return 0
            s = _mp3.decode(state, buf, self.start, self.end, out, gain, info)
            if info[0] == 0:
                if self.eof:
                    return 0
                # needs more data than we have: shouldn't happen with 2 KB ahead
                self.start = self.end
                continue
            self.start += info[0]
            if s:
                return s


# 1. Flat out
_mp3.init(state)
st = Stream(MP3)
samples = frames = 0
dec_us = 0
t0 = time.ticks_us()
worst = 0
while True:
    r0 = st.read_us
    t = time.ticks_us()
    s = st.frame()
    d = time.ticks_diff(time.ticks_us(), t) - (st.read_us - r0)
    if not s:
        break
    if frames == 0:
        print("first frame: %d ch, %d Hz, %d kbit/s" % (info[1], info[2], info[3]))
        hz = info[2]
    frames += 1
    samples += s
    dec_us += d
    worst = max(worst, d)
total = time.ticks_diff(time.ticks_us(), t0)
secs = samples / hz
print("decoded %d frames = %.1f s of audio in %.2f s" % (frames, secs, total / 1e6))
print("  decode %.0f ms per audio second (%.0f%% of one core), worst frame %.1f ms"
      % (dec_us / 1000 / secs, dec_us / 10000 / secs, worst / 1000))
print("  card   %.0f ms per audio second" % (st.read_us / 1000 / secs))
print("  realtime factor x%.1f" % (secs * 1e6 / total))
st.f.close()

# 2. Play
if PLAY_S:
    from machine import I2S
    from system.hexpansion.config import HexpansionConfig
    p = HexpansionConfig(SOUND_PORT).pin
    try:
        I2S(0, sck=p[0], ws=p[1], sd=p[2], mode=I2S.TX, bits=16, format=I2S.STEREO, rate=hz, ibuf=2048).deinit()
    except Exception:
        pass
    i2s = I2S(0, sck=p[0], ws=p[1], sd=p[2], mode=I2S.TX, bits=16, format=I2S.STEREO, rate=hz, ibuf=IBUF)
    _mp3.init(state)
    st = Stream(MP3)
    gain = 96   # not too loud
    written = 0          # samples per channel sent
    t0 = time.ticks_ms()
    last = t0
    worst_gap = 0
    worst_write = 0
    while True:
        now = time.ticks_ms()
        el = time.ticks_diff(now, t0)
        if el > PLAY_S * 1000:
            break
        worst_gap = max(worst_gap, time.ticks_diff(now, last))
        last = now
        # top up to LEAD_MS ahead of what's playing
        while written * 1000 // hz < el + LEAD_MS:
            s = st.frame(gain)
            if not s:
                break
            w = time.ticks_ms()
            i2s.write(memoryview(out)[:s * 4])
            worst_write = max(worst_write, time.ticks_diff(time.ticks_ms(), w))
            written += s
        time.sleep_ms(20)    # stands in for the app drawing a frame
    time.sleep_ms(LEAD_MS + 100)
    i2s.deinit()
    st.f.close()
    print("played %.1f s; worst gap between top-ups %d ms, worst write %d ms (lead %d)"
          % (written / hz, worst_gap, worst_write, LEAD_MS))
print("BENCH DONE")
