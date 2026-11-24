/* _mp3: MP3 decoding for the badge, as a native MicroPython module (a .mpy
 * loaded at run time; no firmware change). The decoder is minimp3 (CC0).
 *
 *   _mp3.STATE                       bytes the state bytearray needs
 *   _mp3.OUT                         bytes the output buffer needs (one frame, stereo)
 *   _mp3.init(state)                 start a new stream
 *   _mp3.decode(state, inbuf, start, end, out, gain, info) -> samples
 *
 * decode() decodes one frame from inbuf[start:end] into out as 16-bit stereo
 * (mono is copied to both channels, ready for I2S.STEREO), scaled by gain/256
 * and clipped. It returns the samples per channel (0: no frame yet: skipped
 * junk, or more data needed) and fills info, an array('i') of 6:
 *   [0] bytes used from inbuf (move start on by this, even when 0 samples)
 *   [1] channels in the file  [2] sample rate  [3] bitrate in kbit/s
 *   [4] left peak  [5] right peak (0..32767, after gain)
 * Hand it at least ~2 KB when you can (a frame is up to 1441 bytes).
 *
 * All memory is the bytearrays passed in (owned by Python, so the GC keeps
 * them); the module allocates nothing.
 */
#include "py/dynruntime.h"

void *mp3_scratch_mem;

#define MINIMP3_IMPLEMENTATION
#define MINIMP3_NO_SIMD
#define MINIMP3_ONLY_MP3
#include "minimp3_heap.h"

#define ALIGN8(n) (((n) + 7) & ~7)
#define DEC_SIZE ALIGN8(sizeof(mp3dec_t))
#define SCRATCH_SIZE ALIGN8(sizeof(mp3dec_scratch_t))
#define STATE_SIZE (DEC_SIZE + SCRATCH_SIZE + 8)   /* + 8: room to align */
#define OUT_SIZE (MINIMP3_MAX_SAMPLES_PER_FRAME * 2)

static mp3dec_t *state_dec(mp_obj_t state) {
    mp_buffer_info_t bi;
    uintptr_t p;
    mp_get_buffer_raise(state, &bi, MP_BUFFER_RW);
    if (bi.len < STATE_SIZE) mp_raise_ValueError("state too small");
    p = ((uintptr_t)bi.buf + 7) & ~(uintptr_t)7;
    mp3_scratch_mem = (void *)(p + DEC_SIZE);
    return (mp3dec_t *)p;
}

static mp_obj_t mp3_init(mp_obj_t state) {
    mp3dec_init(state_dec(state));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(mp3_init_obj, mp3_init);

static mp_obj_t mp3_decode(size_t n_args, const mp_obj_t *args) {
    mp3dec_t *dec = state_dec(args[0]);
    mp_buffer_info_t in, out, inf;
    mp3dec_frame_info_t fi;
    int start, end, gain, samples, i, peak_l = 0, peak_r = 0;
    int16_t *pcm;
    int32_t *info;
    (void)n_args;

    mp_get_buffer_raise(args[1], &in, MP_BUFFER_READ);
    start = (int)mp_obj_get_int(args[2]);
    end = (int)mp_obj_get_int(args[3]);
    if (start < 0 || end > (int)in.len || start > end) mp_raise_ValueError("bad range");
    mp_get_buffer_raise(args[4], &out, MP_BUFFER_WRITE);
    if (out.len < OUT_SIZE || ((uintptr_t)out.buf & 1)) mp_raise_ValueError("out too small");
    gain = (int)mp_obj_get_int(args[5]);
    mp_get_buffer_raise(args[6], &inf, MP_BUFFER_WRITE);
    if (inf.len < 6 * 4 || ((uintptr_t)inf.buf & 3)) mp_raise_ValueError("info must be array('i', 6)");
    info = (int32_t *)inf.buf;
    pcm = (int16_t *)out.buf;

    fi.frame_bytes = 0; fi.channels = 0; fi.hz = 0; fi.bitrate_kbps = 0;
    samples = mp3dec_decode_frame(dec, (const uint8_t *)in.buf + start, end - start, pcm, &fi);

    if (samples > 0) {
        if (fi.channels == 1) {   /* mono: spread out to L,R pairs, from the end */
            for (i = samples - 1; i >= 0; i--) {
                int16_t s = pcm[i];
                pcm[2 * i] = s;
                pcm[2 * i + 1] = s;
            }
        }
        for (i = 0; i < samples * 2; i += 2) {
            int l = pcm[i], r = pcm[i + 1];
            if (gain != 256) {
                l = (l * gain) >> 8;
                r = (r * gain) >> 8;
                if (l > 32767) l = 32767; else if (l < -32768) l = -32768;
                if (r > 32767) r = 32767; else if (r < -32768) r = -32768;
                pcm[i] = (int16_t)l;
                pcm[i + 1] = (int16_t)r;
            }
            if (l < 0) l = -l;
            if (r < 0) r = -r;
            if (l > peak_l) peak_l = l;
            if (r > peak_r) peak_r = r;
        }
    }
    info[0] = fi.frame_bytes;
    info[1] = fi.channels;
    info[2] = fi.hz;
    info[3] = fi.bitrate_kbps;
    info[4] = peak_l > 32767 ? 32767 : peak_l;
    info[5] = peak_r > 32767 ? 32767 : peak_r;
    return mp_obj_new_int(samples);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(mp3_decode_obj, 7, 7, mp3_decode);

/* ---- album art: artcore.c (JPEG in, square PNG out) -----------------------
 *
 *   _mp3.art(readinto, seek, size, buf, n) -> (png_bytes, width, height)
 *
 * readinto(buf) and seek(pos) are an open binary file's methods, size its
 * length, buf a bytearray (>= 512) for reading in chunks. The picture is
 * centre-cropped square and shrunk to n x n (smaller pictures keep their size),
 * as an uncompressed PNG the badge draws quickly. JPEG only: other files raise
 * NotImplementedError; damaged ones ValueError. Memory comes from the
 * MicroPython heap (PSRAM on the badge).
 */
#include "imgcore.h"

void *img_alloc(size_t n) { return m_malloc(n); }
void img_release(void *p) { if (p) m_free(p); }

typedef struct {
    mp_obj_t readinto, seek, buf;
    uint8_t *bytes;
    int cur, fpos, bstart, bhave;
} reader_t;

static int rd_read(void *c, uint8_t *dst, int len) {
    reader_t *r = (reader_t *)c;
    int total = 0;
    while (len > 0) {
        if (r->cur < r->bstart || r->cur >= r->bstart + r->bhave) {
            mp_obj_t n_obj;
            int n;
            if (r->cur != r->fpos) {
                mp_obj_t pos = mp_obj_new_int(r->cur);
                mp_call_function_n_kw(r->seek, 1, 0, &pos);
                r->fpos = r->cur;
            }
            n_obj = mp_call_function_n_kw(r->readinto, 1, 0, &r->buf);
            n = (n_obj == mp_const_none) ? 0 : (int)mp_obj_get_int(n_obj);
            r->bstart = r->fpos;
            r->bhave = n;
            r->fpos += n;
            if (n <= 0) break;
        }
        {
            int off = r->cur - r->bstart, n = r->bhave - off;
            if (n > len) n = len;
            memcpy(dst, r->bytes + off, n);
            dst += n; len -= n; total += n; r->cur += n;
        }
    }
    return total;
}

static int rd_seek(void *c, int pos) {
    ((reader_t *)c)->cur = pos;   /* the file only moves when data is wanted */
    return 0;
}

static mp_obj_t mp3_art(size_t n_args, const mp_obj_t *args) {
    reader_t r;
    imgio_t io;
    imgout_t out;
    mp_buffer_info_t bi;
    mp_obj_t items[3];
    int rc;
    (void)n_args;
    mp_get_buffer_raise(args[3], &bi, MP_BUFFER_RW);
    if (bi.len < 512) mp_raise_ValueError("buffer too small");
    r.readinto = args[0]; r.seek = args[1]; r.buf = args[3];
    r.bytes = (uint8_t *)bi.buf;
    r.cur = r.fpos = r.bstart = r.bhave = 0;
    io.ctx = &r;
    io.size = (int)mp_obj_get_int(args[2]);
    io.read = rd_read;
    io.seek = rd_seek;
    rc = img_make(&io, IMG_THUMB_PNG, (int)mp_obj_get_int(args[4]), 0, &out);
    switch (rc) {
        case IMG_OK: break;
        case IMG_E_UNSUPPORTED: mp_raise_NotImplementedError("only baseline/progressive JPEG");
        case IMG_E_MEMORY: mp_fun_table.raise_msg(mp_fun_table.load_global(MP_QSTR_MemoryError), "picture too big for memory");
        case IMG_E_PARAM: mp_raise_ValueError("bad size");
        default: mp_raise_ValueError("not a readable JPEG");
    }
    items[0] = mp_obj_new_bytes(out.data, out.len);
    items[1] = mp_obj_new_int(out.width);
    items[2] = mp_obj_new_int(out.height);
    img_free(out.data);
    return mp_obj_new_tuple(3, items);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(mp3_art_obj, 5, 5, mp3_art);

mp_obj_t mpy_init(mp_obj_fun_bc_t *self, size_t n_args, size_t n_kw, mp_obj_t *args) {
    MP_DYNRUNTIME_INIT_ENTRY
    mp_store_global(MP_QSTR_art, MP_OBJ_FROM_PTR(&mp3_art_obj));
    mp_store_global(MP_QSTR___name__, MP_OBJ_NEW_QSTR(MP_QSTR__mp3));
    mp_store_global(MP_QSTR_STATE, MP_OBJ_NEW_SMALL_INT(STATE_SIZE));
    mp_store_global(MP_QSTR_OUT, MP_OBJ_NEW_SMALL_INT(OUT_SIZE));
    mp_store_global(MP_QSTR_init, MP_OBJ_FROM_PTR(&mp3_init_obj));
    mp_store_global(MP_QSTR_decode, MP_OBJ_FROM_PTR(&mp3_decode_obj));
    MP_DYNRUNTIME_INIT_EXIT
}
