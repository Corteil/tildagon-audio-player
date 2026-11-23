#!/usr/bin/env python3
"""Put the audio player on a badge and bench-test it. Needs: pip install mpremote

  badge.py deploy                 copy the app to /apps/audioplayer
  badge.py bench                  copy _mp3.mpy + the bench, put media/bench.mp3 on
                                  the card (once), time decoding, play 10 s
  badge.py bench --mp3 /sdcard/Music/x.mp3 --no-play
  badge.py info                   MicroPython version, mpy number, free memory

mpremote runs with `resume` (no soft reset). Files are copied one per mpremote call (copying many in one call has dropped
the badge off USB). Options: --port /dev/ttyACM0, --sd-port 4, --sound-port 2.
"""
import argparse, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = "/apps/audioplayer"
FILES = ["__init__.py", "app.py", "inputs.py", "source.py", "player.py", "library.py", "tags.py",
         "art.py", "imgtool.py", "_imgtool.mpy", "_mp3.mpy", "metadata.json", "tildagon.toml"]


def mp(port, *args, check=True, capture=False):
    # resume: no soft reset, so the badge keeps running and the card stays mounted
    cmd = ["mpremote"] + (["connect", port] if port else []) + ["resume"] + list(args)
    print("$", " ".join(cmd))
    r = subprocess.run(cmd, check=False, capture_output=capture, text=True)
    if check and r.returncode:
        sys.exit("mpremote failed (%d)" % r.returncode)
    return r


def wait_port(port):
    dev = port or "/dev/ttyACM0"
    for _ in range(20):
        if os.path.exists(dev):
            return
        time.sleep(0.5)


def cp(port, src, dst):
    mp(port, "fs", "cp", src, ":" + dst)
    wait_port(port)


def deploy(port, files=FILES):
    mp(port, "fs", "mkdir", ":" + APP, check=False)
    for f in files:
        cp(port, os.path.join(ROOT, f), APP + "/" + f)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["deploy", "bench", "info"])
    ap.add_argument("--port")
    ap.add_argument("--sd-port", type=int, default=4)
    ap.add_argument("--sound-port", type=int, default=2)
    ap.add_argument("--mp3", default="/sdcard/Music/bench.mp3")
    ap.add_argument("--no-play", action="store_true")
    a = ap.parse_args()
    if a.cmd == "info":
        mp(a.port, "exec", "import sys,gc;print(sys.implementation.version,sys.implementation._mpy,gc.mem_free())")
    elif a.cmd == "deploy":
        deploy(a.port)
    else:
        mp(a.port, "fs", "mkdir", ":" + APP, check=False)
        cp(a.port, os.path.join(ROOT, "_mp3.mpy"), APP + "/_mp3.mpy")
        bench = open(os.path.join(ROOT, "natmod", "test", "bench_badge.py")).read()
        bench = bench.replace('MP3 = "/sdcard/Music/bench.mp3"', "MP3 = %r" % a.mp3)
        bench = bench.replace("SD_PORT = 4", "SD_PORT = %d" % a.sd_port)
        bench = bench.replace("SOUND_PORT = 2", "SOUND_PORT = %d" % a.sound_port)
        if a.no_play:
            bench = bench.replace("PLAY_S = 10", "PLAY_S = 0")
        tmp = os.path.join(HERE, ".bench_run.py")
        open(tmp, "w").write(bench)
        if a.mp3 == "/sdcard/Music/bench.mp3":
            # mount the card, then copy the test file unless it's there
            mount = bench.split("mount_sd()\n")[0] + "mount_sd()\n"
            mount += ("try:\n os.stat(MP3); print('HAVE')\nexcept OSError:\n"
                      " try: os.mkdir('/sdcard/Music')\n except OSError: pass\n print('NEED')\n")
            r = mp(a.port, "exec", mount, capture=True)
            print(r.stdout.strip(), r.stderr.strip())
            if "NEED" in r.stdout:
                cp(a.port, os.path.join(ROOT, "media", "bench.mp3"), a.mp3)
        r = mp(a.port, "run", tmp, check=False)
        os.remove(tmp)
        sys.exit(r.returncode)


main()
