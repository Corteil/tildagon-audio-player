#!/bin/sh
# Build _mp3.mpy for the badge inside the firmware's ESP-IDF Docker image.
#
#   ./build_docker.sh [MPY_DIR]
#
# MPY_DIR: the MicroPython tree the badge firmware was built from (1.28.0,
# e0e9fbb); default is the one tildagon-firmware-builds leaves behind.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
MPY_DIR=$(cd "${1:-$HOME/Code/tildagon-firmware-builds/work/2026-v2.2.1-rc1-mirror/badge-2024-software/micropython}" && pwd)
[ -f "$HERE/libs/minimp3_heap.h" ] || "$HERE/fetch_libs.sh"
[ -d "$HERE/.pydeps/elftools" ] || pip install -q --target "$HERE/.pydeps" ar pyelftools
DOCKER=docker
docker info >/dev/null 2>&1 || DOCKER="sudo docker"
$DOCKER run --rm --entrypoint bash -u "$(id -u):$(id -g)" \
    -v "$HERE:/src" -v "$MPY_DIR:/mpy:ro" -e HOME=/tmp \
    ghcr.io/emfcamp/esp_idf:v5.5.1 -c '
set -e
. /opt/esp/idf/export.sh >/dev/null 2>&1
mkdir -p /tmp/bin
for t in gcc ld ar as objcopy objdump nm size strip readelf; do
    ln -sf "$(command -v xtensa-esp-elf-$t)" /tmp/bin/xtensa-esp32-elf-$t
done
export PATH=/tmp/bin:$PATH PYTHONPATH=/src/.pydeps
cd /src
make ARCH=xtensawin MPY_DIR=/mpy clean >/dev/null
make ARCH=xtensawin MPY_DIR=/mpy
'
ls -l "$HERE/_mp3.mpy"
