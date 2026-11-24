#!/bin/sh
# Fetch minimp3 (CC0, by lieff) and JPEGDEC into ./libs, pinned to the tested commit, and
# make libs/minimp3_heap.h: the same decoder with its ~16 KB scratch area moved
# off the C stack (the badge's MicroPython task stack is too small for it) into
# memory the caller passes in (mp3_scratch_mem, set by mp3_mod.c on each call).
set -e
cd "$(dirname "$0")"
mkdir -p libs
if [ ! -d libs/minimp3/.git ]; then
    git clone -q https://github.com/lieff/minimp3 libs/minimp3
fi
git -C libs/minimp3 fetch -q origin
git -C libs/minimp3 checkout -q 48e3a08
echo "minimp3 at 48e3a08"

# JPEGDEC (Apache 2.0, Larry Bank) for album art, at the commit Tildagon-gallery uses
if [ ! -d libs/jpegdec/.git ]; then
    git clone -q https://github.com/bitbank2/JPEGDEC libs/jpegdec
fi
git -C libs/jpegdec fetch -q origin
git -C libs/jpegdec checkout -q 484cb4e1466eea5382b6ff6387365dec81734d2b
echo "jpegdec at 484cb4e"

sed -e '/^int mp3dec_decode_frame(mp3dec_t \*dec/,$ {
    s/mp3dec_scratch_t scratch;/mp3dec_scratch_t *scratch_p = (mp3dec_scratch_t *)mp3_scratch_mem;/
    s/&scratch\([^_.]\)/scratch_p\1/g
    s/scratch\./scratch_p->/g
}' libs/minimp3/minimp3.h > libs/minimp3_heap.h
n=$(grep -c "scratch_p" libs/minimp3_heap.h)
[ "$n" -ge 10 ] || { echo "patching minimp3 failed ($n changes)"; exit 1; }
if sed -n '/^int mp3dec_decode_frame(mp3dec_t \*dec/,$p' libs/minimp3_heap.h | grep -q "scratch\.\|&scratch[^_]"; then
    echo "patching minimp3 left a stack scratch"; exit 1
fi
echo "libs/minimp3_heap.h written ($n uses of the heap scratch)"
