# Builds _mp3.mpy, the native MP3 decoder the player loads from its own folder.
#
#   make ARCH=xtensawin MPY_DIR=/path/to/micropython     for the badge (ESP32-S3)
#   make ARCH=x64       MPY_DIR=/path/to/micropython     for the PC unix port (tests)
#
# Run ./fetch_libs.sh first. ./build_docker.sh does it all in the firmware's
# ESP-IDF Docker image (the toolchain isn't installed on the Pi itself).
# Build helpers shim.c and mpy_ld_wrap.py come from Tildagon-gallery's natmod
# (see the comments there: they fix real failures on the badge).
MPY_DIR ?= ../../micropython
MOD = _mp3
ARCH ?= xtensawin

J = libs/jpegdec/src
SRC = mp3_mod.c shim.c artcore.c lib_jpegdec.c

CFLAGS += -fno-tree-loop-distribute-patterns -DNO_SIMD -Ilibs -I. -Ishim -I$(J) -Os -w
CFLAGS += -fdata-sections
XTENSA_LIB := $(abspath $(dir $(realpath $(shell command -v xtensa-esp32-elf-gcc 2>/dev/null)))../lib)
ifneq (,$(wildcard $(XTENSA_LIB)/xtensa_esp32s3.so))
CFLAGS += -mdynconfig=$(XTENSA_LIB)/xtensa_esp32s3.so
endif
LINK_RUNTIME = 1

include $(MPY_DIR)/py/dynruntime.mk

ifeq ($(ARCH),xtensawin)
MPY_LD = $(PYTHON) $(CURDIR)/mpy_ld_wrap.py $(MPY_DIR)/tools/mpy_ld.py
endif

install: $(MOD).mpy
	cp $(MOD).mpy ..
