"""Album art: the cover in a track's tags, or a cover picture in its folder,
cropped square, shrunk to SIZE px and kept in the folder's .art/ as a small
uncompressed PNG, so it is quick to draw next time.

    a = find(track_path, tag_dict, build=True)  -> (path, w, h) or None

Shrinking is _mp3.art() (the JPEG decoder in the player's own native module:
artcore.c + JPEGDEC). It blocks for a moment (a big cover can take a few
hundred ms), so the player only builds art between tracks, or for Settings >
Make album art. PNG covers aren't shrunk on the badge (the PNG decoder would
use too much of its internal RAM); small ones are drawn as they are.
"""
import os

try:
    from .names import entries, join, split, low
except ImportError:
    from names import entries, join, split, low

try:
    from . import _mp3
except (ImportError, ValueError):       # the native part doesn't suit this firmware
    try:
        import _mp3                     # the PC tests' stand-in
    except (ImportError, ValueError):
        _mp3 = None

SIZE = 120              # pixels, square
DIR = ".art"
NAMES = ("cover", "folder", "front", "album", "albumart", "albumartsmall")
PICS = (".jpg", ".jpeg", ".png")
RAW_MAX = 40000         # pictures that can't be shrunk are drawn as they are up to this many bytes
CHUNK = 4096

_failed = set()         # sources that couldn't be done this run
_folders = {}           # folder -> its cover picture's name, or None


def _exists(p):
    try:
        os.stat(p)
        return True
    except OSError:
        return False


def _remove(p):
    try:
        os.remove(p)
    except OSError:
        pass


def _split(path):
    d, n = split(path)
    return d or "/", n


def folder_cover(folder):
    """Name of the cover picture in a folder (cover.jpg, folder.jpg ... or the
    only picture there), or None."""
    if folder in _folders:
        return _folders[folder]
    pics = []
    for n, is_dir in entries(folder):
        ln = low(n)
        if not is_dir and not ln.startswith(".") and ln.endswith(PICS):
            pics.append(n)
    pick = None
    for n in sorted(pics, key=low):
        stem = low(n).rpartition(".")[0]
        if stem in NAMES or stem.startswith("albumart_"):
            pick = n
            break
    if pick is None and len(pics) == 1:
        pick = pics[0]
    _folders[folder] = pick
    return pick


def forget(folder=None):
    """Look for covers afresh (after the card changes)."""
    if folder is None:
        _folders.clear()
        _failed.clear()
    else:
        _folders.pop(folder, None)


def _fnv(b):
    h = 0x811C9DC5
    for c in b:
        h = ((h ^ c) * 0x01000193) & 0xFFFFFFFF
    return h


def _cache_for(folder, key):
    """(cache folder, key) as str. Normally the album's own .art/; for a
    folder whose path isn't UTF-8 (names.py) the card's /.art/, the key
    prefixed with a hash of the folder, because ctx.image only takes str paths."""
    if isinstance(folder, str):
        return folder + "/" + DIR, key
    try:
        from .library import mounts
    except ImportError:
        from library import mounts
    root = ""
    for m in mounts():                      # the card the folder is on
        if folder.startswith(m.encode() + b"/"):
            root = m
            break
    return root + "/" + DIR, "d%08x_%s" % (_fnv(folder), key)


def _png_size(path):
    try:
        with open(path, "rb") as f:
            h = f.read(24)
        if h[:8] == b"\x89PNG\r\n\x1a\n":
            return (int.from_bytes(h[16:20], "big"), int.from_bytes(h[20:24], "big"))
    except OSError:
        pass
    return (SIZE, SIZE)


class _Window:
    """Part of an open file (a cover inside an MP3) as a file of its own."""
    def __init__(self, f, off, n):
        self.f, self.off, self.n, self.pos = f, off, n, 0

    def seek(self, pos):
        self.pos = max(0, min(pos, self.n))
        self.f.seek(self.off + self.pos)

    def readinto(self, buf):
        k = min(len(buf), self.n - self.pos)
        if k <= 0:
            return 0
        got = self.f.readinto(memoryview(buf)[:k]) or 0
        self.pos += got
        return got


def _shrink(f, off, n, out):
    """The JPEG at f[off:off+n] as a SIZE x SIZE PNG in out; (w, h)."""
    w = _Window(f, off, n)
    w.seek(0)
    png, pw, ph = _mp3.art(w.readinto, w.seek, n, bytearray(CHUNK), SIZE)
    tmp = out + (b".part" if isinstance(out, bytes) else ".part")
    try:
        with open(tmp, "wb") as o:
            o.write(png)
        os.rename(tmp, out)
    except OSError:
        _remove(tmp)
        raise
    return (pw, ph)


def find(track, tags, build=True):
    folder, name = _split(track)
    emb = tags.get("art")
    if emb:
        # named by the picture's size: an album's tracks usually carry the same
        # cover, so it is shrunk once for them all
        key = "e%d" % emb[1]
        src, off, n, jpeg = track, emb[0], emb[1], emb[2] == "image/jpeg"
    else:
        cover = folder_cover(folder)
        if cover is None:
            return None
        # (a cover named in code page 437 gets a plain ASCII key)
        key = "f_" + "".join(c if c.isalpha() or c.isdigit() else "_" for c in low(cover).rpartition(".")[0])
        src, off = join(folder, cover), 0
        try:
            n = os.stat(src)[6]
        except OSError:
            return None
        jpeg = not low(cover).endswith(".png")
    cache, key = _cache_for(folder, key)
    out = cache + "/" + key + ".png"
    if _exists(out):
        w, h = _png_size(out)
        return (out, w, h)
    ident = (folder, key)
    if ident in _failed:
        return None
    if not (jpeg and _mp3 is not None):
        # can't shrink it here: a small picture file is drawn as it is
        if not emb and n <= RAW_MAX and isinstance(src, str):
            return (src, SIZE, SIZE)
        if n <= RAW_MAX and build:          # (a copy with a str path: ctx.image won't take bytes)
            raw = cache + "/" + key + (".jpg" if jpeg else ".png")
            if not _exists(raw):
                try:
                    os.mkdir(cache)
                except OSError:
                    pass
                try:
                    _copy(src, off, n, raw)
                except OSError:
                    _failed.add(ident)
                    return None
            return (raw, SIZE, SIZE)
        _failed.add(ident)
        return None
    if not build:
        return None
    try:
        os.mkdir(cache)
    except OSError:
        pass
    try:
        with open(src, "rb") as f:
            w, h = _shrink(f, off, n, out)
        return (out, w, h)
    except Exception as e:
        print("audioplayer: no art for", track, repr(e))
        _failed.add(ident)
        return None


def build_all(folder, tag_reader, progress=None):
    """Make the art for every track under folder (Settings > Make album art).
    progress(path) is called for each track. Returns how many have art."""
    try:
        from .library import walk_tracks
    except ImportError:
        from library import walk_tracks
    n = 0
    for p in walk_tracks(folder):
        if progress:
            progress(p)
        if find(p, tag_reader(p)):
            n += 1
    return n
