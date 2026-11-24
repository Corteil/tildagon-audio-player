"""File names that aren't valid UTF-8.

The badge's FAT driver keeps long file names in code page 437 (MicroPython's
FatFs default), so a name with an accent or symbol in it (Ed Sheeran's "÷")
comes back as bytes that aren't UTF-8, and os.listdir() of its folder raises
UnicodeError. Folders are therefore listed as bytes: a name that decodes
stays a str, one that doesn't stays bytes (it still opens: MicroPython takes
bytes paths), and any path with such a name in it is bytes throughout.

    entries(folder)      [(name, is_dir), ...]: names str, or bytes when they aren't UTF-8
    join(a, b)           a + "/" + b, bytes if either is
    split(path)          (folder, name), like str.rpartition("/")
    show(name)           a str for the screen (code page 437 decoded)
    low(name)            show(name).lower(): for sorting and extensions
    stem(name)           the name without its extension
"""
import os

# code page 437, bytes 0x80..0xFF
_CP437 = ("ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜ¢£¥₧ƒáíóúñÑªº¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐"
          "└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩≡±≥≤⌠⌡÷≈°∙·√ⁿ²■ ")


def as_bytes(p):
    return p if isinstance(p, bytes) else p.encode()


def join(a, b):
    if isinstance(a, bytes) or isinstance(b, bytes):
        return as_bytes(a) + b"/" + as_bytes(b)
    return a + "/" + b


def split(path):
    d, _, n = path.rpartition(b"/" if isinstance(path, bytes) else "/")
    return d, n


def show(name):
    if not isinstance(name, bytes):
        return name
    try:
        return name.decode()
    except UnicodeError:
        return "".join(chr(c) if c < 128 else _CP437[c - 128] for c in name)


def low(name):
    return show(name).lower()


def stem(name):
    s = name.rpartition(b"." if isinstance(name, bytes) else ".")[0]
    return s or name


def _decode(b):
    try:
        return b.decode()
    except UnicodeError:
        return b


def entries(folder):
    out = []
    path = as_bytes(folder)
    try:
        if hasattr(os, "ilistdir"):                 # the badge: type comes with the name
            for e in os.ilistdir(path):
                out.append((_decode(e[0]), e[1] == 0x4000))
        else:                                        # a PC (the tests)
            for n in os.listdir(path):
                try:
                    d = os.stat(path + b"/" + n)[0] & 0x4000 != 0
                except OSError:
                    d = False
                out.append((_decode(n), d))
    except OSError:
        pass
    return out
