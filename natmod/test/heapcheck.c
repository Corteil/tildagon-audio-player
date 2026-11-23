/* Decode an MP3 to raw 16-bit PCM on stdout with minimp3. Built twice:
 * with the original minimp3.h and with the patched minimp3_heap.h (scratch on
 * the heap); the two outputs must be identical. */
#include <stdio.h>
#include <stdlib.h>
void *mp3_scratch_mem;
#define MINIMP3_IMPLEMENTATION
#define MINIMP3_NO_SIMD
#define MINIMP3_ONLY_MP3
#include HEADER
int main(int argc, char **argv) {
    static unsigned char buf[16 << 20];
    static short pcm[MINIMP3_MAX_SAMPLES_PER_FRAME];
    mp3dec_t d; mp3dec_frame_info_t fi;
    FILE *f = fopen(argv[1], "rb"); size_t n = fread(buf, 1, sizeof buf, f), pos = 0;
    mp3_scratch_mem = malloc(32768);
    mp3dec_init(&d);
    while (pos < n) {
        int s = mp3dec_decode_frame(&d, buf + pos, (int)(n - pos), pcm, &fi);
        if (!fi.frame_bytes) break;
        pos += fi.frame_bytes;
        fwrite(pcm, 2, s * fi.channels, stdout);
    }
    return 0;
}
