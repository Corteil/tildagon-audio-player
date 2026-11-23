"""Album art: the cover in a track's tags, or a cover picture in its folder,
shrunk to SIZE px and kept in the folder's .art/ so it is quick to draw next
time.

    a = find(track_path, tag_dict, build=True)  -> (path, w, h) or None

Shrinking uses the gallery's imgtool (_imgtool.mpy, JPEGDEC/PNGdec/JPEGENC).
It blocks for a moment (a big cover can take a few hundred ms), so the player
only builds art between tracks, or for Settings > Make album art. Without
imgtool, small JPEG covers are drawn as they are and big ones are left out.
"""
import os

try:
    from . import imgtool
except (ImportError, ValueError):       # the native part doesn't suit this firmware
    try:
        import imgtool                  # the PC tests' stand-in
    except (ImportError, ValueError):
        imgtool = None

SIZE = 120              # pixels, longest side
QUALITY = 85
DIR = ".art"
NAMES = ("cover", "folder", "front", "album", "albumart", "albumartsmall")
PICS = (".jpg", ".jpeg", ".png")
RAW_MAX = 40000         # without imgtool, JPEGs up to this many bytes are drawn as they are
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
    d, _, n = path.rpartition("/")
    return d or "/", n


def folder_cover(folder):
    """Name of the cover picture in a folder (cover.jpg, folder.jpg ... or the
    only picture there), or None."""
    if folder in _folders:
        return _folders[folder]
    pics = []
    try:
        for n in os.listdir(folder):
            low = n.lower()
            if not n.startswith(".") and low.endswith(PICS):
                pics.append(n)
    except OSError:
        pass
    pick = None
    for n in sorted(pics):
        stem = n.lower().rpartition(".")[0]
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


def _size(path):
    if imgtool is not None:
        try:
            return imgtool.size(path)
        except Exception:
            pass
    return (SIZE, SIZE)


def _copy(src, off, n, dst):
    buf = bytearray(CHUNK)
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        fi.seek(off)
        while n > 0:
            got = fi.readinto(memoryview(buf)[:min(CHUNK, n)])
            if not got:
                break
            fo.write(memoryview(buf)[:got])
            n -= got


def find(track, tags, build=True):
    folder, name = _split(track)
    emb = tags.get("art")
    if emb:
        # named by the picture's size: an album's tracks usually carry the same
        # cover, so it is shrunk once for them all
        key = "e%d" % emb[1]
        src = None
    else:
        cover = folder_cover(folder)
        if cover is None:
            return None
        key = "f_" + cover.rpartition(".")[0]
        src = folder + "/" + cover
    cache = folder + "/" + DIR
    out = "%s/%s.jpg" % (cache, key)
    if _exists(out):
        w, h = _size(out)
        return (out, w, h)
    ident = (folder, key)
    if not build or ident in _failed:
        return None
    try:
        os.mkdir(cache)
    except OSError:
        pass
    tmp = out + ".part"
    raw = None
    try:
        if emb:
            raw = out + ".src"
            _copy(track, emb[0], emb[1], raw)
            src = raw
        if imgtool is None:
            if src.lower().endswith(".png") or (emb and emb[2] != "image/jpeg") or os.stat(src)[6] > RAW_MAX:
                raise ValueError("too big to draw without imgtool")
            if raw:
                os.rename(raw, out)
                raw = None
                return (out, SIZE, SIZE)
            return (src, SIZE, SIZE)
        w, h = imgtool.resize(src, tmp, SIZE, QUALITY)
        os.rename(tmp, out)
        return (out, w, h)
    except Exception as e:
        print("audioplayer: no art for", track, repr(e))
        _failed.add(ident)
        _remove(tmp)
        return None
    finally:
        if raw:
            _remove(raw)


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
