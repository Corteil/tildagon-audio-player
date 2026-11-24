/* Host build of the album-art path (artcore.c + JPEGDEC) for test/_mp3.py. */
#include <stdlib.h>
#include <string.h>
#include "imgcore.h"
void *img_alloc(size_t n) { return malloc(n); }
void img_release(void *p) { free(p); }
typedef struct { const uint8_t *d; int n, pos; } mem_t;
static int mread(void *c, uint8_t *b, int len) {
    mem_t *m = c; int k = m->n - m->pos; if (k > len) k = len; if (k < 0) k = 0;
    memcpy(b, m->d + m->pos, k); m->pos += k; return k;
}
static int mseek(void *c, int pos) { ((mem_t *)c)->pos = pos; return 0; }
int host_art(const uint8_t *data, int len, int size, uint8_t **out, int *outlen, int *w, int *h) {
    mem_t m = { data, len, 0 };
    imgio_t io = { &m, len, mread, mseek };
    imgout_t o;
    int rc = img_make(&io, IMG_THUMB_PNG, size, 0, &o);
    if (rc) return rc;
    *out = o.data; *outlen = (int)o.len; *w = o.width; *h = o.height;
    return 0;
}
void host_free(void *p) { free(p); }
