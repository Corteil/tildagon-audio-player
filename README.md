# Audio Player for the Tildagon

Plays MP3 and WAV files from the SD hexpansion in stereo on an I2S amp (two
MAX98357As, one set to left and one to right) on a hexpansion port, with album art.
No firmware change: the MP3 decoder is a native module (`_mp3.mpy`) in the app's
own folder.

Install it from the badge's app store, under Media.

## Using it

Put music in a `Music` folder on the SD card (or anywhere on the card if there
is no `Music` folder). Folders are albums.

| Screen | Keys |
|---|---|
| List | UP/DOWN move, CONFIRM open folder / play from that track, CANCEL up a folder (at the top: leave the app; the music carries on), RIGHT now playing |
| Now playing | CONFIRM play/pause, LEFT/RIGHT tap: previous/next, hold: rewind/fast forward, UP/DOWN volume, CANCEL back to the list |
| Settings | Volume, Shuffle, Repeat (off/all/one), LED meter, Sound port (default 2), SD slot (default 4), Make album art, Stop and exit |

A USB keyboard's Space/Backspace are next/previous.

**Album art**: the cover in the MP3's tags (ID3 APIC), or `cover.jpg`,
`folder.jpg`, `front.jpg`, `album.jpg`, `AlbumArt_*.jpg` (or PNG), or the only picture in
the folder. It is cropped square, shrunk to 120 px once and kept in the folder's `.art/` as a
small PNG. JPEG covers are shrunk on the badge; PNG covers are only shown if they
are small (under 40 KB), as the PNG decoder would take too much internal RAM.
Shrinking takes a moment, so it happens between tracks; Settings > Make album
art does the whole card at once.

**LED meter**: the ring shows the right channel up the right side and the left
up the left while music plays; the badge's own pattern comes back on pause.

## Formats

* **MP3**: MPEG-1/2/2.5 Layer III, CBR or VBR, mono or stereo, 8 to 48 kHz.
  Duration and seeking use the Xing/Info header when there is one.
* **WAV**: 8 or 16-bit PCM, mono or stereo.

Mono plays on both speakers.

## Files

| File | What |
|---|---|
| `app.py` | the app: screens, queue, settings (`/audioplayer_settings.txt` in flash) |
| `player.py` | stereo I2S output, kept `LEAD_MS` ahead from the background task |
| `source.py` | MP3 (via `_mp3`) and WAV decoding to 16-bit stereo |
| `tags.py` | ID3v1/v2.2/v2.3/v2.4 names and embedded cover |
| `art.py` | finding, shrinking and caching covers |
| `library.py` | the SD card and its folders |
| `_mp3.mpy`, `natmod/` | native code: the MP3 decoder ([minimp3](https://github.com/lieff/minimp3), CC0) and the album-art JPEG shrinker (`artcore.c`, trimmed from Tildagon-gallery, on [JPEGDEC](https://github.com/bitbank2/JPEGDEC), Apache 2.0) |
| `inputs.py` | buttons, joystick and keyboard, from Tildagon-gallery |

## Building `_mp3.mpy`

Built for MicroPython 1.28.0 (mpy 11014), as the badge firmware. If the
firmware's MicroPython changes, rebuild:

```sh
natmod/build_docker.sh          # in the ESP-IDF Docker image; makes natmod/_mp3.mpy
cp natmod/_mp3.mpy .
```

minimp3's 16 KB scratch area lives on the C stack upstream; `fetch_libs.sh`
moves it into a buffer the module is given (the badge's task stack is too
small), and `natmod/test/heapcheck.c` checks the result decodes bit for bit
like the original.

## Tests

```sh
python3 tests/test_player.py     # PC: decoder (host build), tags, art, player, app
tools/badge.py bench             # on the badge: decode speed and 10 s of sound
tools/badge.py deploy            # copy the app to /apps/audioplayer
```

## Internal RAM

Native code has to live in the ESP32-S3's internal RAM, and stays there until
the badge restarts. With the gallery's whole imgtool (85 KB) loaded next to the
MP3 decoder, internal RAM ran out (24 bytes free): the screen stopped updating
and USB dropped while the music played on. `_mp3.mpy` now holds the MP3 decoder
and a JPEG-only shrinker in about 46 KB.
