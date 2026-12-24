"""Fake ``inference.run_stream``: run_stream's progress and cancel protocol without a model.

    python -m inference.run_stream --progress-json --no-audio --input IN --output OUT [options]

FAKE_FLASHVSR (environment): ok (default), fail (an error after 2 chunks, exit 1, a
traceback and FlashVSR+'s last line "RuntimeError: ..."; the temporary file is left for the
app to remove), nodone (exit 0 without the done event), hang (ignores cancel), estimate (the
first total is an estimate, too low, the exact one comes later). FAKE_FLASHVSR_FRAMES (48),
FAKE_FLASHVSR_CHUNK (seconds per 16 frames, 0.05). The arguments and a few environment
variables go to FAKE_FLASHVSR_RECORD (else <output>.args.json). The video: the input's first
frames scaled up by ffmpeg (FAKE_FFMPEG), without audio, as FlashVSR+ writes it with
--no-audio; without FAKE_FFMPEG a copy of the input.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

PREFIX = "@@progress "


def emit(event: str, **fields) -> None:
    sys.stdout.write(PREFIX + json.dumps({"event": event, **fields}) + "\n")
    sys.stdout.flush()


def write_video(source: Path, output: Path, frames: int) -> None:
    ffmpeg = os.environ.get("FAKE_FFMPEG")
    if not ffmpeg:
        shutil.copyfile(source, output)
        return
    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(source), "-map", "0:v:0",
                    "-frames:v", str(frames), "-vf", "scale=iw*2:ih*2", "-c:v", "mpeg4",
                    str(output)], check=True, stdin=subprocess.DEVNULL)


def main() -> int:
    args = sys.argv[1:]
    value = lambda flag: args[args.index(flag) + 1] if flag in args else None
    source, output = Path(value("--input")), Path(value("--output"))
    mode = os.environ.get("FAKE_FLASHVSR", "ok")
    frames = int(os.environ.get("FAKE_FLASHVSR_FRAMES", "48"))
    chunk = float(os.environ.get("FAKE_FLASHVSR_CHUNK", "0.05"))
    if value("--max-frames"):
        frames = min(frames, int(value("--max-frames")))
    record = {"args": args, "cwd": os.getcwd(), "pid": os.getpid(),
              "env": {k: os.environ.get(k) for k in ("PYTHONUNBUFFERED", "NO_COLOR", "TEMP",
                                                     "TORCHINDUCTOR_CACHE_DIR",
                                                     "STUDIO_ENV_CHECK")}}
    Path(os.environ.get("FAKE_FLASHVSR_RECORD") or str(output) + ".args.json").write_text(
        json.dumps(record), encoding="utf-8")
    canceled = threading.Event()

    def read() -> None:
        for line in sys.stdin:
            if line.strip() == "cancel" and mode != "hang":
                canceled.set()
                return

    threading.Thread(target=read, daemon=True).start()
    print("FlashVSR+ (fake) starting", flush=True)
    time.sleep(chunk)
    estimate = mode == "estimate"
    emit("start", input=str(source), output=str(output), width=None, height=2160,
         total_frames=frames - 10 if estimate else frames, total_exact=not estimate)
    temporary = output.with_name(f".{output.stem}.cache{output.suffix}")
    temporary.write_bytes(b"partial")
    emit("temporary", path=str(temporary))
    produced = 0
    index = 0
    while produced < frames:
        if canceled.is_set():
            temporary.unlink(missing_ok=True)
            print("\nCanceled", file=sys.stderr, flush=True)
            return 130
        time.sleep(chunk)
        step = min(16, frames - produced)
        produced += step
        index += 1
        exact = not estimate or index > 1
        emit("chunk", index=index, frames=step, produced=produced, seconds=chunk,
             total_frames=frames if exact else frames - 10, total_exact=exact)
        if mode == "fail" and index == 2:
            print("Traceback (most recent call last):\n  ...", file=sys.stderr, flush=True)
            print("RuntimeError: fake failure in chunk 2", file=sys.stderr, flush=True)
            return 1
    temporary.unlink(missing_ok=True)
    write_video(source, output, produced)
    if mode == "nodone":
        return 0
    emit("done", output=str(output), frames=produced, fps=round(produced / (index * chunk), 4),
         total_seconds=1.0, inference_seconds=round(index * chunk, 1), vram_peak_gib=9.5,
         ram_peak_gib=12.0, size_bytes=output.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
