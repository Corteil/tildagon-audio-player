"""Where the music is: the SD card(s), and the folders and tracks on them.

    roots()                  ["/sdcard/Music", ...]: each mounted card's Music
                             folder, or the card itself if it has none
    mount(port)              mount the SD hexpansion in that slot at /sdcard if
                             no card is mounted yet (the SD Card app usually does)
    listing(folder)          (folders, tracks): names, sorted, dot-files left out
    walk_tracks(folder)      every track under folder, folder by folder
"""
import os

try:
    from . import source
except ImportError:
    import source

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
        try:
            names = os.listdir(m)
        except OSError:
            names = []
        music = [n for n in names if n.lower() == MUSIC.lower() and _isdir(m + "/" + n)]
        out.append(m + "/" + music[0] if music else m)
    return out


def _key(n):
    return n.lower()


def listing(folder):
    dirs, tracks = [], []
    try:
        names = os.listdir(folder)
    except OSError:
        return dirs, tracks
    for n in names:
        if n.startswith("."):
            continue
        p = folder + "/" + n
        if source.playable(n):
            tracks.append(n)
        elif _isdir(p):
            dirs.append(n)
    dirs.sort(key=_key)
    tracks.sort(key=_key)
    return dirs, tracks


def walk_tracks(folder, depth=0):
    dirs, tracks = listing(folder)
    for t in tracks:
        yield folder + "/" + t
    if depth < MAX_DEPTH:
        for d in dirs:
            yield from walk_tracks(folder + "/" + d, depth + 1)
