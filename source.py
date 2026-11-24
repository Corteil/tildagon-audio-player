"""Audio files as a stream of 16-bit stereo frames, ready for I2S.STEREO.

    src = open_source(path)        # an Mp3 or a Wav, by the file's extension
    src.rate, src.channels, src.duration (seconds, 0 if unknown), src.kbps
    n = src.read(gain)             # samples per channel now in src.out (n * 4 bytes), 0 at the end
    src.peak_l, src.peak_r         # loudest sample of that read, 0..32767
    src.seek(seconds)              # jump (MP3: close, by the VBR table or the bitrate)
    src.position()                 # seconds decoded so far
    src.close()

gain is 0..512 (256 = as recorded; above that is clipped). Mono files come out on both channels.

MP3 needs the native module _mp3.mpy (natmod/; MicroPython 1.28, mpy 11014).
If it won't load, `mp3_ok` is False and only WAV plays. WAV: 8 or 16-bit PCM,
mono or stereo, any rate the I2S driver takes.
"""
import sys
from array import array

try:
    from . import _mp3
except (ImportError, ValueError):          # not in the app folder, or the wrong mpy
    try:
        import _mp3                        # the PC tests' stand-in
    except (ImportError, ValueError):
        _mp3 = None

mp3_ok = _mp3 is not None
EXTS = (".mp3", ".wav") if mp3_ok else (".wav",)

INBUF = 8192       # MP3 bytes read at a time (a frame is up to 1441)
LOW = 2048         # refill when fewer than this are left
WAV_FRAMES = 1152  # WAV samples per channel per read (same as an MP3 frame)

_VIPER = sys.implementation.name == "micropython"
if _VIPER:
    import micropython

    @micropython.viper
    def _wav16(src: ptr16, dst: ptr16, n: int, ch: int, gain: int, pk: ptr32):
        """n samples per channel of 16-bit PCM (ch 1 or 2) -> stereo, scaled."""
        pl = 0
        pr = 0
        i = 0
        while i < n:
            if ch == 2:
                l = int(src[2 * i])
                r = int(src[2 * i + 1])
                if r & 0x8000:
                    r -= 0x10000
            else:
                l = int(src[i])
                r = 0
            if l & 0x8000:
                l -= 0x10000
            if ch != 2:
                r = l
            if gain != 256:
                l = (l * gain) >> 8
                r = (r * gain) >> 8
                if l > 32767:
                    l = 32767
                elif l < -32768:
                    l = -32768
                if r > 32767:
                    r = 32767
                elif r < -32768:
                    r = -32768
            dst[2 * i] = l & 0xFFFF
            dst[2 * i + 1] = r & 0xFFFF
            if l < 0:
                l = 0 - l
            if r < 0:
                r = 0 - r
            if l > pl:
                pl = l
            if r > pr:
                pr = r
            i += 1
        pk[0] = pl
        pk[1] = pr

    @micropython.viper
    def _wav8(src: ptr8, dst: ptr16, n: int, ch: int, gain: int, pk: ptr32):
        """n samples per channel of 8-bit unsigned PCM -> 16-bit stereo, scaled."""
        pl = 0
        pr = 0
        i = 0
        while i < n:
            if ch == 2:
                l = (int(src[2 * i]) - 128) << 8
                r = (int(src[2 * i + 1]) - 128) << 8
            else:
                l = (int(src[i]) - 128) << 8
                r = l
            if gain != 256:
                l = (l * gain) >> 8
                r = (r * gain) >> 8
                if l > 32767:
                    l = 32767
                elif l < -32768:
                    l = -32768
                if r > 32767:
                    r = 32767
                elif r < -32768:
                    r = -32768
            dst[2 * i] = l & 0xFFFF
            dst[2 * i + 1] = r & 0xFFFF
            if l < 0:
                l = 0 - l
            if r < 0:
                r = 0 - r
            if l > pl:
                pl = l
            if r > pr:
                pr = r
            i += 1
        pk[0] = pl
        pk[1] = pr
else:
    def _convert(src, dst, n, ch, gain, pk, bits):
        """Plain Python twin of the viper converters (the PC tests)."""
        import struct
        if bits == 16:
            vals = struct.unpack_from("<%dh" % (n * ch), src)
        else:
            vals = [(b - 128) << 8 for b in src[:n * ch]]
        pl = pr = 0
        outv = []
        for i in range(n):
            l = vals[ch * i]
            r = vals[ch * i + 1] if ch == 2 else l
            l = (l * gain) >> 8
            r = (r * gain) >> 8
            outv += (l, r)
            pl = max(pl, abs(l))
            pr = max(pr, abs(r))
        struct.pack_into("<%dh" % (2 * n), dst, 0, *[max(-32768, min(32767, v)) for v in outv])
        pk[0] = min(pl, 32767)
        pk[1] = min(pr, 32767)

    def _wav16(src, dst, n, ch, gain, pk):
        _convert(src, dst, n, ch, gain, pk, 16)

    def _wav8(src, dst, n, ch, gain, pk):
        _convert(src, dst, n, ch, gain, pk, 8)


def id3_size(f):
    """Bytes of ID3v2 tag at the start of an open file (0 if none); leaves the
    file there."""
    f.seek(0)
    h = f.read(10)
    if len(h) == 10 and h[:3] == b"ID3":
        size = (h[6] << 21) | (h[7] << 14) | (h[8] << 7) | h[9]
        n = 10 + size + (10 if h[5] & 0x10 else 0)
    else:
        n = 0
    f.seek(n)
    return n


def _file_size(f):
    f.seek(0, 2)
    n = f.tell()
    f.seek(0)
    return n


class Mp3:
    def __init__(self, path):
        if _mp3 is None:
            raise OSError("no MP3 decoder (_mp3.mpy) for this firmware")
        self.f = open(path, "rb")
        self.buf = bytearray(INBUF)
        self.mv = memoryview(self.buf)
        self.state = bytearray(_mp3.STATE)
        self.out = bytearray(_mp3.OUT)
        self.info = array("i", [0] * 6)
        self.peak_l = self.peak_r = 0
        size = _file_size(self.f)
        self.audio_end = size
        f = self.f
        f.seek(size - 128)
        if size > 128 and f.read(3) == b"TAG":
            self.audio_end = size - 128
        self.audio_start = id3_size(f)
        self._reset()
        self.toc = None
        self.frames = 0          # from a Xing/Info header, if there is one
        self._probe()
        self.samples = 0
        self._first = self._decode(256)   # the first frame: rate and channels
        if not self._first:
            self.close()
            raise ValueError("no MP3 audio found")
        self.rate = self.info[2]
        self.channels = self.info[1]
        self.kbps = self.info[3]
        spf = 1152 if self.rate >= 32000 else 576
        if self.frames:
            self.duration = self.frames * spf / self.rate
        else:
            self.duration = (self.audio_end - self.audio_start) * 8 / (self.kbps * 1000) if self.kbps else 0
        if self.frames and self.duration:
            self.kbps = int((self.audio_end - self.audio_start) * 8 / self.duration / 1000)
        self._pending = True     # the first frame is waiting in out

    def _reset(self):
        self.start = self.end = 0
        self.eof = False
        _mp3.init(self.state)

    def _probe(self):
        """A Xing/Info header in the first frame: frame count and seek table."""
        self._refill()
        b = self.buf
        i = b.find(b"\xff", self.start, self.end)
        if i < 0:
            return
        j = -1
        for tag in (b"Xing", b"Info"):
            j = b.find(tag, i, min(i + 64, self.end))
            if j >= 0:
                break
        if j < 0 or j + 8 > self.end:
            return
        flags = int.from_bytes(b[j + 4:j + 8], "big")
        k = j + 8
        if flags & 1:
            self.frames = int.from_bytes(b[k:k + 4], "big")
            k += 4
        if flags & 2:
            k += 4
        if flags & 4 and k + 100 <= self.end:
            self.toc = bytes(b[k:k + 100])

    def _refill(self):
        if self.eof or self.end - self.start >= LOW:
            return
        n = self.end - self.start
        if self.start:
            self.mv[:n] = self.mv[self.start:self.end]
        self.start, self.end = 0, n
        room = min(INBUF - n, self.audio_end - self.f.tell())
        got = self.f.readinto(self.mv[n:n + room]) if room > 0 else 0
        if not got:
            self.eof = True
        else:
            self.end += got

    def _decode(self, gain):
        while True:
            self._refill()
            if self.end <= self.start:
                return 0
            s = _mp3.decode(self.state, self.buf, self.start, self.end, self.out, gain, self.info)
            used = self.info[0]
            if used == 0:
                if self.eof:
                    return 0
                self.start = self.end     # junk the decoder can't use: drop it
                continue
            self.start += used
            if s:
                self.peak_l = self.info[4]
                self.peak_r = self.info[5]
                return s

    def read(self, gain=256):
        if self._pending:
            self._pending = False
            s = self._first
            if gain != 256:         # the first frame was decoded at full volume
                _wav16(bytes(self.out[:s * 4]), self.out, s, 2, gain, self.info)
                self.peak_l, self.peak_r = self.info[0], self.info[1]
            self.samples += s
            return s
        s = self._decode(gain)
        self.samples += s
        return s

    def position(self):
        return self.samples / self.rate

    def seek(self, seconds):
        if not self.duration:
            return
        frac = max(0.0, min(0.999, seconds / self.duration))
        span = self.audio_end - self.audio_start
        if self.toc:      # VBR: the table maps percent of time to 256ths of the file
            p = frac * 100
            i = min(99, int(p))
            a = self.toc[i]
            b = self.toc[i + 1] if i < 99 else 256
            off = int((a + (b - a) * (p - i)) * span / 256)
        else:
            off = int(frac * span)
        self.f.seek(self.audio_start + off)
        self._reset()
        self._pending = False
        self.samples = int(frac * self.duration * self.rate)

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass


class Wav:
    def __init__(self, path):
        f = self.f = open(path, "rb")
        h = f.read(12)
        if len(h) < 12 or h[:4] != b"RIFF" or h[8:12] != b"WAVE":
            f.close()
            raise ValueError("not a WAV file")
        fmt = None
        self.data_start = self.data_len = 0
        while True:
            c = f.read(8)
            if len(c) < 8:
                break
            n = int.from_bytes(c[4:8], "little")
            if c[:4] == b"fmt ":
                fmt = f.read(n)
                if n & 1:
                    f.read(1)
            elif c[:4] == b"data":
                self.data_start = f.tell()
                self.data_len = n
                break
            else:
                f.seek(f.tell() + n + (n & 1))
        if fmt is None or not self.data_start:
            f.close()
            raise ValueError("WAV without fmt or data")
        tag = int.from_bytes(fmt[0:2], "little")
        self.channels = int.from_bytes(fmt[2:4], "little")
        self.rate = int.from_bytes(fmt[4:8], "little")
        self.bits = int.from_bytes(fmt[14:16], "little")
        if tag == 0xFFFE and len(fmt) >= 26:      # WAVE_FORMAT_EXTENSIBLE
            tag = int.from_bytes(fmt[24:26], "little")
        if tag != 1 or self.bits not in (8, 16) or self.channels not in (1, 2):
            f.close()
            raise ValueError("only 8/16-bit PCM WAV, mono or stereo")
        self.block = self.channels * self.bits // 8
        size = _file_size(f)
        self.data_len = min(self.data_len or size, size - self.data_start)
        self.data_len -= self.data_len % self.block
        self.duration = self.data_len / self.block / self.rate
        self.kbps = self.rate * self.block * 8 // 1000
        self.raw = bytearray(WAV_FRAMES * self.block)
        self.out = bytearray(WAV_FRAMES * 4)
        self.pk = array("i", [0, 0])
        self.peak_l = self.peak_r = 0
        self.f.seek(self.data_start)
        self.done = 0           # data bytes read

    def read(self, gain=256):
        left = self.data_len - self.done
        if left <= 0:
            return 0
        want = min(len(self.raw), left)
        got = self.f.readinto(memoryview(self.raw)[:want])
        if not got:
            return 0
        got -= got % self.block
        self.done += got
        n = got // self.block
        conv = _wav16 if self.bits == 16 else _wav8
        conv(self.raw, self.out, n, self.channels, gain, self.pk)
        self.peak_l, self.peak_r = self.pk[0], self.pk[1]
        return n

    def position(self):
        return self.done / self.block / self.rate

    def seek(self, seconds):
        n = int(max(0, seconds) * self.rate) * self.block
        self.done = min(n, self.data_len)
        self.f.seek(self.data_start + self.done)

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass


def _low(name):
    if isinstance(name, bytes):     # a name that isn't UTF-8 (names.py): its extension is ASCII
        return "".join(chr(c) if c < 128 else "?" for c in name).lower()
    return name.lower()


def open_source(path):
    p = _low(path)
    if p.endswith(".mp3"):
        return Mp3(path)
    if p.endswith(".wav"):
        return Wav(path)
    raise ValueError("not a file this player knows")


def playable(name):
    n = _low(name)
    return any(n.endswith(e) for e in EXTS)
