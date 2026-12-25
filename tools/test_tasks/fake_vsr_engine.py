"""A stand-in for the command lines of ReCaVSR, RelayVSR, SeedVR2 and SwiftVR
(tools/check_engines.py).

Copied as ``inference.py`` (ReCaVSR, RelayVSR, SeedVR2) or ``scripts/inference.py``
(SwiftVR) into a fake engine folder. FAKE_ENGINE says which one it plays,
FAKE_ENGINE_MODE what happens: ok, fail (exit 3 after some progress), noout
(exit 0 without a video), hang (progress, then waits; for cancel). The video is
the input, scaled up by ffmpeg (FAKE_FFMPEG), without audio, like the engines
write it. The arguments, folder and environment go to ``<output>.args.json``.

They all follow FlashVSR+'s agreement: ``@@progress`` JSON
lines, a temporary file next to the output, and "cancel" on stdin ends it with 130 and
without the temporary file. FAKE_ENGINE_MODE stuck: like hang, but it ignores the cancel;
estimate: the first total is a guess (too low), as for an .mkv input.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path


def arg(name: str, default: str = "") -> str:
    args = sys.argv[1:]
    return args[args.index(name) + 1] if name in args else default


def frame_count(path: str) -> int:
    ffprobe = str(Path(os.environ["FAKE_FFMPEG"]).with_name("ffprobe.exe"))
    out = subprocess.run([ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0",
                          "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    return int(out.strip() or 0)


def emit(event: str, **fields) -> None:
    sys.stdout.write("@@progress " + json.dumps({"event": event, **fields}) + "\n")
    sys.stdout.flush()


def agreement(engine: str, mode: str, source: str, output: str) -> int:
    """RelayVSR: windows of --window-size frames that share one; ReCaVSR: blocks of 21, then 8;
    SwiftVR: clips of --clip-len frames, the first with one more; SeedVR2: the work done, a
    few frames at a time."""
    canceled = threading.Event()

    def watch() -> None:
        for line in sys.stdin:
            if line.strip() == "cancel" and mode != "stuck":
                canceled.set()
                return

    if "--progress-json" not in sys.argv or ("--scale" in sys.argv and "--height" in sys.argv):
        return 4
    threading.Thread(target=watch, daemon=True).start()
    total, guess = frame_count(source), 20
    known = mode != "estimate"
    emit("start", input=source, output=output, total_frames=total if known else guess,
         total_exact=known)
    temporary = Path(output).with_name(".engine-fake" + Path(output).suffix)
    temporary.write_bytes(b"partial")
    emit("temporary", path=str(temporary))
    if engine == "swiftvr":
        later = int(arg("--clip-len"))
        first = later + 1
    elif engine == "seedvr":
        first = later = 4
    else:
        first = 21 if engine == "recavsr" else int(arg("--window-size"))
        later = 8 if engine == "recavsr" else first - 1
    done, index = 0, 0
    while done < total:
        time.sleep(0.05)
        frames = min(first if index == 0 else later, total - done)
        done += frames
        # The first window is slow (compiling), and ReCaVSR's second: not the speed.
        slow = index < (2 if engine == "recavsr" else 1)
        emit("chunk", index=index, frames=frames, produced=done,
             seconds=30.0 if slow else frames / 10, total_exact=known,
             total_frames=total if known else max(guess, done))
        print(f"frames {done}/{total} (window {index}: {frames} frames in 0.05s)", flush=True)
        if mode == "fail" and index == 1:
            temporary.unlink()
            print("RuntimeError: fake failure", file=sys.stderr, flush=True)
            # x265 writes what it had to say when the process ends (outputs under 720p).
            print("x265 [warning]: Source height < 720p; disabling lookahead-slices",
                  file=sys.stderr, flush=True)
            return 3
        if mode in ("hang", "stuck") and canceled.wait(600):
            temporary.unlink()
            print("\nCanceled", file=sys.stderr, flush=True)
            return 130
        index += 1
    temporary.unlink()
    if mode == "noout":
        return 0
    codec = ["-c:v", "ffv1"] if arg("--video-codec") == "ffv1" else ["-c:v", "mpeg4"]
    if "444" in arg("--video-pix-fmt"):      # for an odd size, which mpeg4 cannot hold
        codec = ["-c:v", "libx264", "-pix_fmt", arg("--video-pix-fmt")]
    model = arg("--model-scale", "4").replace("auto", "4")
    scale, height = arg("--scale", arg("--upscale", model)), arg("--height")
    even = 4 if engine == "relayvsr" else 2           # what the width is a multiple of
    size = f"{even}*trunc({height}*iw*max(sar\\,1)/ih/{even}+0.5):{height}" if height else \
        f"iw*{scale}:ih*{scale}"
    if arg("--resolution"):                           # SwiftVR's: stretched to it
        size = arg("--resolution").replace("x", ":")
    subprocess.run([os.environ["FAKE_FFMPEG"], "-v", "error", "-y", "-i", source, "-vf",
                    f"scale={size}", "-an", *codec, output], check=True,
                   stdin=subprocess.DEVNULL)
    emit("done", frames=total, fps=total / 5.0, output=output, inference_seconds=5.0,
         vram_peak_gib=12.34)
    print(f"Saved {total} frames to {output} (5.00s)", flush=True)
    return 0


def main() -> int:
    engine = os.environ["FAKE_ENGINE"]
    mode = os.environ.get("FAKE_ENGINE_MODE", "ok")
    source, output = arg("--input"), arg("--output")
    Path(os.environ.get("FAKE_ENGINE_RECORD") or output + ".args.json").write_text(json.dumps({
        "args": sys.argv[1:], "cwd": os.getcwd(), "pid": os.getpid(),
        "env": {k: os.environ.get(k) for k in ("TEMP", "TMP", "PYTHONPATH", "PYTHONUNBUFFERED",
                                               "TORCHINDUCTOR_CACHE_DIR", "STUDIO_ENV_CHECK")},
    }), encoding="utf-8")
    return agreement(engine, mode, source, output)


if __name__ == "__main__":
    sys.exit(main())
