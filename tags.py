"""Track names from ID3 tags (v2.2, v2.3, v2.4 and v1), without reading
pictures into memory.

    t = read(path)
    t["title"], t["artist"], t["album"], t["track"]   (missing ones absent)
    t.get("art")      (file offset, length, mime) of an embedded cover, front cover preferred
"""

_TEXT = {b"TIT2": "title", b"TPE1": "artist", b"TALB": "album", b"TRCK": "track",
         b"TPE2": "albumartist",
         b"TT2": "title", b"TP1": "artist", b"TAL": "album", b"TRK": "track", b"TP2": "albumartist"}
_PIC = (b"APIC", b"PIC")
MAX_TEXT = 200      # bytes of a text frame looked at


def _syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _utf16(b, big):
    out = []
    i = 0
    n = len(b) - 1
    while i < n:
        c = (b[i] << 8 | b[i + 1]) if big else (b[i + 1] << 8 | b[i])
        i += 2
        if c == 0:
            break
        if 0xD800 <= c < 0xDC00 and i < n:      # surrogate pair: one character the font won't have
            i += 2
            c = 0x3F
        out.append(chr(c))
    return "".join(out)


def text(b):
    """An ID3 text frame's bytes (encoding byte first) as a str."""
    if not b:
        return ""
    enc, b = b[0], b[1:]
    if enc == 1:                                    # UTF-16 with a BOM
        if b[:2] == b"\xfe\xff":
            s = _utf16(b[2:], True)
        elif b[:2] == b"\xff\xfe":
            s = _utf16(b[2:], False)
        else:
            s = _utf16(b, False)
    elif enc == 2:
        s = _utf16(b, True)
    else:
        z = b.find(b"\x00")
        if z >= 0:
            b = b[:z]
        if enc == 3:
            try:
                s = b.decode("utf-8")
            except UnicodeError:
                s = "".join(chr(c) if c < 128 else "?" for c in b)
        else:                                       # Latin-1
            s = "".join(chr(c) for c in b)
    return s.strip()


def _skip_string(b, i, enc):
    """Index just past a terminated string starting at b[i]."""
    if enc in (1, 2):
        while i + 1 < len(b):
            if b[i] == 0 and b[i + 1] == 0:
                return i + 2
            i += 2
        return len(b)
    z = b.find(b"\x00", i)
    return len(b) if z < 0 else z + 1


def _picture(f, start, size, v2):
    """(offset, length, mime, type) of the image inside a picture frame."""
    head = f.read(min(size, 300))
    if len(head) < 4:
        return None
    enc = head[0]
    if v2:                      # PIC: 3-letter format ("JPG", "PNG")
        fmt = head[1:4].upper()
        mime = "image/png" if fmt == b"PNG" else "image/jpeg"
        i = 4
    else:
        z = head.find(b"\x00", 1)
        if z < 0:
            return None
        mime = head[1:z].decode().lower() if z > 1 else "image/jpeg"
        i = z + 1
    if i >= len(head):
        return None
    ptype = head[i]
    i = _skip_string(head, i + 1, enc)
    if i >= len(head):
        return None
    if "png" in mime or head[i:i + 4] == b"\x89PNG":
        mime = "image/png"
    elif "jpeg" in mime or "jpg" in mime or head[i:i + 2] == b"\xff\xd8":
        mime = "image/jpeg"
    else:
        return None
    return (start + i, size - i, mime, ptype)


def _v2(f, out):
    h = f.read(10)
    if len(h) < 10 or h[:3] != b"ID3":
        return False
    ver = h[3]
    flags = h[5]
    end = 10 + _syncsafe(h[6:10])
    if flags & 0x80 and ver < 4:
        return True             # whole-tag unsynchronisation: rare, skip it
    pos = 10
    if flags & 0x40:            # extended header
        e = f.read(4)
        pos += _syncsafe(e) if ver == 4 else 4 + int.from_bytes(e, "big")
        f.seek(pos)
    v2 = ver == 2
    hl = 6 if v2 else 10
    best = None
    while pos + hl <= end:
        fh = f.read(hl)
        if len(fh) < hl or fh[0] == 0:
            break
        if v2:
            fid = fh[:3]
            size = int.from_bytes(fh[3:6], "big")
        else:
            fid = fh[:4]
            size = _syncsafe(fh[4:8]) if ver == 4 else int.from_bytes(fh[4:8], "big")
        body = pos + hl
        if size <= 0 or body + size > end:
            break
        fflags = 0 if v2 else fh[9]
        if fid in _TEXT and not fflags & 0x0E:
            out.setdefault(_TEXT[fid], text(f.read(min(size, MAX_TEXT))))
        elif fid in _PIC and not fflags & 0x0E:
            p = _picture(f, body, size, v2)
            if p and (best is None or (p[3] == 3 and best[3] != 3)):
                best = p
        pos = body + size
        f.seek(pos)
    if best:
        out["art"] = best[:3]
    return True


def _v1(f, out):
    try:
        f.seek(-128, 2)
    except OSError:
        return
    b = f.read(128)
    if len(b) == 128 and b[:3] == b"TAG":
        for key, a, z in (("title", 3, 33), ("artist", 33, 63), ("album", 63, 93)):
            s = text(b"\x00" + b[a:z])
            if s:
                out.setdefault(key, s)
        if b[125] == 0 and b[126]:
            out.setdefault("track", str(b[126]))


def read(path):
    out = {}
    try:
        with open(path, "rb") as f:
            _v2(f, out)
            if "title" not in out:
                _v1(f, out)
    except (OSError, ValueError, IndexError):
        pass
    for k in [k for k in out if out[k] == ""]:
        del out[k]
    return out
