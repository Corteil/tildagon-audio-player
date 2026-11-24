"""Where the music is: the SD card(s), and the folders and tracks on them.

    roots()                  ["/sdcard/Music", ...]: each mounted card's Music
                             folder, or the card itself if it has none
    mount(port)              mount the SD hexpansion in that slot at /sdcard if
                             no card is mounted yet (the SD Card app usually does)
    listing(folder)          (folders, tracks): names, sorted, dot-files left out
    walk_tracks(folder)      every track under folder, folder by folder

Names that aren't UTF-8 come back as bytes (see names.py).
"""
import os

try:
    from . import source
    from .names import entries, join, low
except ImportError:
    import source
    from names import entries, join, low

MUSIC = "Music"
MAX_DEPTH = 6


def _isdir(path):
    try:
        return os.stat(path)[0] & 0x4000 != 0
    except OSError:
        return False


def mounts():
    try:
        names = os.listdir("/")
    except OSError:
        return []
    out = []
    for n in sorted(names):
        if n.startswith("sdcard"):
            try:
                os.listdir("/" + n)
            except OSError:
                continue
            out.append("/" + n)
    return out


def mount(port):
    """Mount the SD hexpansion in slot `port` at /sdcard (as the gallery and
    the SD Card app do). True if a card is mounted afterwards."""
    if mounts():
        return True
    try:
        import vfs
        from machine import SDCard
        from system.hexpansion.config import HexpansionConfig
        c = HexpansionConfig(port)
        c.ls_pin[0].init(c.ls_pin[0].OUT)
        c.ls_pin[0].on()
        vfs.mount(SDCard(slot=3, sck=c.pin[2], cs=c.pin[0], mosi=c.pin[1], miso=c.pin[3]), "/sdcard")
        print("audioplayer: mounted the SD card in slot", port)
    except Exception as e:
        print("audioplayer: no SD card in slot %s: %r" % (port, e))
    return bool(mounts())


def roots():
    out = []
    for m in mounts():
        music = [n for n, d in entries(m) if d and isinstance(n, str) and n.lower() == MUSIC.lower()]
        out.append(m + "/" + music[0] if music else m)
    return out


def listing(folder):
    dirs, tracks = [], []
    for n, is_dir in entries(folder):
        if low(n).startswith("."):
            continue
        if is_dir:
            dirs.append(n)
        elif source.playable(n):
            tracks.append(n)
    dirs.sort(key=low)
    tracks.sort(key=low)
    return dirs, tracks


def walk_tracks(folder, depth=0):
    dirs, tracks = listing(folder)
    for t in tracks:
        yield join(folder, t)
    if depth < MAX_DEPTH:
        for d in dirs:
            yield from walk_tracks(join(folder, d), depth + 1)
