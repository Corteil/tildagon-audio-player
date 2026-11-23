"""Stand-in for the badge's native _mp3 module on a PC/Pi (the tests): the same
decoder (host_mp3.so, from make_host.py) with the same Python interface."""
import ctypes, os
_lib = ctypes.CDLL(os.path.join(os.path.dirname(os.path.abspath(__file__)), "host_mp3.so"))
STATE = _lib.host_state_size()
OUT = _lib.host_out_size()


def _ptr(b, off=0):
    return ctypes.byref((ctypes.c_char * len(b)).from_buffer(b), off)


def init(state):
    if len(state) < STATE:
        raise ValueError("state too small")
    _lib.host_init(_ptr(state))


def decode(state, inbuf, start, end, out, gain, info):
    if start < 0 or end > len(inbuf) or start > end:
        raise ValueError("bad range")
    if len(out) < OUT:
        raise ValueError("out too small")
    if len(info) < 6:
        raise ValueError("info must be array('i', 6)")
    src = bytes(inbuf[start:end])
    ia = (ctypes.c_int32 * 6)()
    s = _lib.host_decode(_ptr(state), src, end - start, _ptr(out), gain, ia)
    for i in range(6):
        info[i] = ia[i]
    return s
