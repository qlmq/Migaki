"""Upscale a video, or remove its noise or blur, with NVIDIA's RTX Video Super Resolution.

Run by the task (main.py) with the Python of an environment that has PyTorch (CUDA) and
nvidia-vfx, not the app's: only those and the standard library here.

    python -u upscale.py --input in.mkv --output out.mp4 --size 3840x2160 --quality HIGH
        --ffmpeg ffmpeg.exe --ffprobe ffprobe.exe [--progress-json] --encoder <ffmpeg options>

ffmpeg decodes the input into a pipe and encodes what comes out of another with the options
after ``--encoder`` (all the rest of the command line; their ``-pix_fmt:v`` is what the frames
are written in). In between everything stays on the GPU: YUV -> 10-bit RGB -> nvidia-vfx ->
YUV. The effect takes one frame at a time and keeps nothing of the ones before.

Every frame of the input is written, at its average frame rate, without audio. The input's
matrix and range tags are followed (untagged: BT.709 from 720 lines up, BT.601 below) and the
output is BT.709, limited range, with left-sited chroma: as the other engines read and write.

With --progress-json: "@@progress {json}" lines (start, temporary, chunk, done), and a "cancel"
line on stdin ends it like Ctrl+C, with exit status 130. An error ends it with exit status 1
and the reason on stderr's last line.
"""

from __future__ import annotations

import _thread
import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from fractions import Fraction
from pathlib import Path

CANCELED = 130
REPORT_SECONDS = 0.5        # between two chunk events
WAIT = 0.1                  # no wait is longer, so that a cancel gets through on Windows
BUFFERS = 4                 # frames waiting on each side of the GPU
# Kr and Kb by ffprobe's color_space.
MATRICES = {"bt709": (0.2126, 0.0722), "fcc": (0.30, 0.11), "bt470bg": (0.299, 0.114),
            "smpte170m": (0.299, 0.114), "smpte240m": (0.212, 0.087),
            "bt2020nc": (0.2627, 0.0593), "bt2020c": (0.2627, 0.0593)}
HDR = {"smpte2084": "PQ", "arib-std-b67": "HLG"}
PLANAR = re.compile(r"yuv(j?)(420|422|444)p(?:(9|10|12|14|16)le)?")


class Failure(Exception):
    """An error whose text says it all (no traceback)."""


def say(text: str, stream=None) -> None:
    """One write with the newline, so that no other output lands inside the line."""
    stream = stream or sys.stdout
    stream.write(text + "\n")
    stream.flush()


# -- the input ------------------------------------------------------------------

class Input:
    """What ffprobe says about the first video stream."""

    def __init__(self, path: str, ffprobe: str):
        if not Path(path).is_file():
            raise Failure(f"Input not found: {path}")
        entries = ("stream=width,height,pix_fmt,color_range,color_space,color_transfer,"
                   "chroma_location,avg_frame_rate,r_frame_rate,nb_frames,duration"
                   ":format=duration")
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", entries,
             "-of", "json", path], stdin=subprocess.DEVNULL, capture_output=True)
        try:
            data = json.loads(result.stdout.decode("utf-8", "replace") or "{}")
        except ValueError:
            data = {}
        if not data.get("streams"):
            lines = result.stderr.decode("utf-8", "replace").split("\n")
            raise Failure("The input has no video that ffmpeg can read"
                          + "".join(f": {line.strip()}" for line in lines[:1] if line.strip()))
        stream = data["streams"][0]
        self.width, self.height = stream["width"], stream["height"]
        self.rate = next((rate for rate in map(_fraction, (stream.get("avg_frame_rate"),
                                                           stream.get("r_frame_rate"))) if rate),
                         Fraction(30))
        self.frames = int(stream["nb_frames"]) if str(stream.get("nb_frames")).isdigit() else None
        self.exact = self.frames is not None
        seconds = stream.get("duration") or data.get("format", {}).get("duration")
        if not self.exact and seconds:
            self.frames = max(1, round(float(seconds) * self.rate))
        self.hdr = HDR.get(stream.get("color_transfer"))
        # What ffmpeg decodes into: the input's own format when it is a planar YUV one.
        name = stream.get("pix_fmt") or ""
        self.full = stream.get("color_range") == "pc" or name.startswith("yuvj")
        rgb = stream.get("color_space") == "gbr" or name.startswith(("rgb", "bgr", "gbr", "pal"))
        if rgb:
            name = "gbrp10le"
        elif not PLANAR.fullmatch(name):
            name = "yuv444p10le"        # (4:1:1, alpha, packed, big-endian, ...)
        self.format = name
        self.siting = stream.get("chroma_location")
        self.weights = None
        if not rgb:
            tagged = MATRICES.get(stream.get("color_space"))
            self.weights = tagged or MATRICES["bt709" if self.height >= 720 else "smpte170m"]
            self.colors = (f"{stream['color_space'] if tagged else 'bt709' if self.height >= 720 else 'bt601'} "
                           f"{'full' if self.full else 'limited'} range"
                           f"{'' if tagged else ' (untagged, chosen by height)'}")
        else:
            self.colors = "RGB"


def _fraction(text) -> Fraction | None:
    try:
        value = Fraction(str(text))
    except (ValueError, ZeroDivisionError):
        return None
    return value if value > 0 else None


class Layout:
    """The planes of a frame of an ffmpeg pixel format, one after the other in its bytes."""

    def __init__(self, name: str, width: int, height: int):
        self.name, self.width, self.height = name, width, height
        self.packed = name == "p010le"          # U and V interleaved, the value in the high bits
        found = PLANAR.fullmatch("yuv420p10le" if self.packed else name)
        self.rgb = name == "gbrp10le"
        if not found and not self.rgb:
            raise Failure(f"Unknown pixel format: {name}")
        chroma = "444" if self.rgb else found[2]
        self.bits = 10 if self.rgb else int(found[3] or 8)
        self.half_width, self.half_height = chroma != "444", chroma == "420"
        self.chroma = (-(-height // 2) if self.half_height else height,
                       -(-width // 2) if self.half_width else width)
        self.samples = height * width + 2 * self.chroma[0] * self.chroma[1]
        self.bytes = self.samples * (2 if self.bits > 8 else 1)


# -- colors (on the GPU) --------------------------------------------------------

def _cubic(t: float) -> float:
    """The Catmull-Rom kernel."""
    t = abs(t)
    if t < 1:
        return 1.5 * t ** 3 - 2.5 * t ** 2 + 1
    return -0.5 * t ** 3 + 2.5 * t ** 2 - 4 * t + 2 if t < 2 else 0.0


def _padded(plane, dim: int, count: int):
    """``count`` copies of the first and the last row or column before and after."""
    import torch

    first, last = plane.narrow(dim, 0, 1), plane.narrow(dim, plane.shape[dim] - 1, 1)
    shape = [-1, -1]
    shape[dim] = count
    return torch.cat([first.expand(shape), plane, last.expand(shape)], dim)


def double(plane, dim: int, centered: bool):
    """Twice the rows (dim 0) or columns (1). A chroma sample sits on the first of its two
    luma samples or (``centered``) between them."""
    import torch

    size = plane.shape[dim]
    wide = _padded(plane, dim, 3)
    halves = []
    for offset in ((-0.25, 0.25) if centered else (0.0, 0.5)):
        first = -1 if offset < 0 else 0
        weights = [(tap, _cubic(tap - offset)) for tap in range(first - 1, first + 3)]
        halves.append(sum(wide.narrow(dim, 3 + tap, size) * weight
                          for tap, weight in weights if weight))
    return torch.stack(halves, dim + 1).flatten(dim, dim + 1)


def halve(plane, dim: int, centered: bool):
    """The opposite of ``double``: half the rows or columns, filtered."""
    size = plane.shape[dim] // 2
    wide = _padded(plane, dim, 4)
    middle = 0.5 if centered else 0.0
    weights = [(tap, _cubic((tap - middle) / 2) / 2) for tap in range(-3, 5)]
    total = sum(weight for _, weight in weights)
    picked = [slice(None), slice(None)]
    result = 0
    for tap, weight in weights:
        if weight:
            picked[dim] = slice(4 + tap, 4 + tap + 2 * size, 2)
            result = result + wide[tuple(picked)] * (weight / total)
    return result


def to_rgb(raw, layout: Layout, weights, full: bool, siting: str | None):
    """A frame's bytes (uint8, on the GPU) as (3, H, W) RGB, 0 to 1."""
    import torch

    values = (raw.view(torch.uint16) if layout.bits > 8 else raw).to(torch.float32)
    height, width = layout.height, layout.width
    luma, first, second = values.split([height * width, *[layout.chroma[0] * layout.chroma[1]] * 2])
    luma = luma.view(height, width)
    chroma = [plane.view(layout.chroma) for plane in (first, second)]
    if layout.rgb:
        green, (blue, red) = luma, chroma
        return torch.stack([red, green, blue]) / 1023
    unit = 2 ** (layout.bits - 8)
    top = 2 ** layout.bits - 1
    luma = luma / top if full else (luma - 16 * unit) / (219 * unit)
    planes = []
    for plane in chroma:
        plane = (plane - 128 * unit) / (top if full else 224 * unit)
        if layout.half_height:
            plane = double(plane, 0, siting not in ("topleft", "top"))
        if layout.half_width:
            plane = double(plane, 1, siting in ("center", "top", "bottom"))
        planes.append(plane[:height, :width])
    blue, red = planes
    kr, kb = weights
    kg = 1 - kr - kb
    return torch.stack([luma + 2 * (1 - kr) * red,
                        luma - (2 * kb * (1 - kb) * blue + 2 * kr * (1 - kr) * red) / kg,
                        luma + 2 * (1 - kb) * blue])


def from_rgb(rgb, layout: Layout):
    """(3, H, W) RGB, 0 to 1, as the bytes of a BT.709 limited range frame."""
    import torch

    kr, kb = MATRICES["bt709"]
    red, green, blue = rgb
    luma = kr * red + (1 - kr - kb) * green + kb * blue
    unit = 2 ** (layout.bits - 8)
    planes = [luma * (219 * unit) + 16 * unit]
    for color, weight in ((blue, kb), (red, kr)):
        plane = (color - luma) / (2 * (1 - weight))
        if layout.half_width:
            plane = halve(plane, 1, False)
        if layout.half_height:
            plane = halve(plane, 0, True)
        planes.append(plane * (224 * unit) + 128 * unit)
    if layout.packed:
        planes[1:] = [torch.stack(planes[1:], 2)]
    values = torch.cat([plane.flatten() for plane in planes]).round_()
    values = values.clamp_(0, 2 ** layout.bits - 1)
    if layout.bits == 8:
        return values.to(torch.uint8)
    values = values.to(torch.int32)
    return (values << 6 if layout.packed else values).to(torch.uint16).view(torch.uint8)


def pack(rgb):
    """(3, H, W), 0 to 1 -> nvidia-vfx's RGB10A2: (H, W) uint32, red in the low bits."""
    import torch

    red, green, blue = (rgb.clamp(0, 1) * 1023).round_().to(torch.int32)
    return (red | green << 10 | blue << 20 | -(1 << 30)).contiguous().view(torch.uint32)


def unpack(packed):
    import torch

    values = packed.view(torch.int32)
    return torch.stack([values >> shift & 1023 for shift in (0, 10, 20)]).to(torch.float32) / 1023


# -- ffmpeg ---------------------------------------------------------------------

class Program:
    """An ffmpeg at the other end of a pipe; its messages are passed on."""

    def __init__(self, args: list[str], **pipes):
        self.last = ""
        self.process = subprocess.Popen(args, stderr=subprocess.PIPE, bufsize=0, **pipes)
        self.messages = threading.Thread(target=self._read, daemon=True)
        self.messages.start()

    def _read(self) -> None:
        for line in iter(self.process.stderr.readline, b""):
            text = line.decode("utf-8", "replace").rstrip()
            if text:
                self.last = text
                say(text, sys.stderr)

    def wait(self) -> int:
        while self.process.poll() is None:
            time.sleep(WAIT / 5)
        self.messages.join(1.0)
        return self.process.returncode

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.wait()


def decoder(ffmpeg: str, path: str, pixel_format: str) -> Program:
    return Program([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-noautorotate",
                    "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "rawvideo",
                    "-pix_fmt", pixel_format, "pipe:1"],
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)


def encoder(ffmpeg: str, path: str, layout: Layout, rate: Fraction, aspect: str,
            options: list[str]) -> Program:
    tags = "range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
    return Program([ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin", "-nostats", "-y",
                    "-f", "rawvideo", "-pixel_format", layout.name,
                    "-video_size", f"{layout.width}x{layout.height}", "-framerate", str(rate),
                    "-i", "pipe:0", "-vf", f"setparams={tags},setsar={aspect.replace(':', '/')}",
                    *options, path], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)


class Buffers:
    """Frames in page-locked memory (for the GPU's copies): ``free`` ones, each with the event
    of the copy that has to end first, and ``ready`` ones."""

    def __init__(self, size: int, cuda: bool):
        import torch

        self.free, self.ready = queue.Queue(), queue.Queue()
        for _ in range(BUFFERS):
            self.free.put((torch.empty(size, dtype=torch.uint8, pin_memory=cuda), None))


def take(source: queue.Queue, check):
    """The next item; ``check`` raises when none will come."""
    while True:
        try:
            return source.get(timeout=WAIT)
        except queue.Empty:
            check()


def read_frames(program: Program, buffers: Buffers) -> None:
    """The decoder's output into the buffers, then None (on a thread)."""
    while True:
        buffer, copied = buffers.free.get()
        if copied is not None:
            copied.synchronize()
        view, done = memoryview(buffer.numpy()), 0
        while done < len(view):
            count = program.process.stdout.readinto(view[done:])
            if not count:
                buffers.ready.put(None)     # a part of a frame: the decoder's exit code says why
                return
            done += count
        buffers.ready.put(buffer)


def write_frames(program: Program, buffers: Buffers) -> None:
    """The buffers into the encoder's input until None comes (on a thread)."""
    try:
        while (item := buffers.ready.get()) is not None:
            buffer, copied = item
            if copied is not None:
                copied.synchronize()
            view, done = memoryview(buffer.numpy()), 0
            while done < len(view):
                done += program.process.stdin.write(view[done:])
            buffers.free.put((buffer, None))
        program.process.stdin.close()
    except OSError:
        pass                                # the encoder ended: its exit code says why


# -- the run --------------------------------------------------------------------

def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--size", required=True, help="the output's, WxH")
    parser.add_argument("--aspect", default="1:1", help="the output's pixel aspect ratio")
    parser.add_argument("--quality", default="HIGH", help="nvidia-vfx's QualityLevel")
    parser.add_argument("--strength", type=float, default=1.0)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--device", default="cuda", help="cpu: for checks, without nvidia-vfx's GPU part")
    parser.add_argument("--progress-json", action="store_true")
    parser.add_argument("--encoder", nargs=argparse.REMAINDER, required=True,
                        help="the rest of the command line: ffmpeg's options for the output")
    return parser.parse_args()


def watch_cancel() -> None:
    """A "cancel" line on stdin stops the run like Ctrl+C.

    The pipe is looked at now and then, not read ahead: while a read waits on it, Windows
    holds up everything else that touches the program's stdin, and loading numpy's DLLs does
    (the import never ended)."""
    if sys.stdin is None or sys.platform != "win32":
        return
    import ctypes
    import msvcrt

    peek = ctypes.WinDLL("kernel32").PeekNamedPipe
    peek.argtypes = [ctypes.c_void_p] * 6
    pipe = msvcrt.get_osfhandle(sys.stdin.fileno())
    waiting = ctypes.c_ulong()

    def watch() -> None:
        text = b""
        # (0: the other end is closed, or stdin is no pipe)
        while peek(pipe, None, None, None, ctypes.addressof(waiting), None):
            if waiting.value:
                text += os.read(sys.stdin.fileno(), waiting.value)
                if b"cancel" in text.split():
                    _thread.interrupt_main()
                    return
            time.sleep(WAIT)

    threading.Thread(target=watch, daemon=True).start()


def libraries(device: str):
    """PyTorch and nvidia-vfx's effect."""
    try:
        import torch
        from nvvfx import VideoSuperRes
    except ImportError as error:
        raise Failure(f"{error}: this task needs PyTorch (CUDA) and nvidia-vfx in the Python "
                      f"environment of {sys.executable}") from None
    if device == "cuda" and not torch.cuda.is_available():
        raise Failure("PyTorch finds no CUDA GPU (an RTX GPU and PyTorch's CUDA version are needed)")
    return torch, VideoSuperRes


def upscale(args: argparse.Namespace, programs: list[Program]) -> None:
    def emit(event: str, **fields) -> None:
        if args.progress_json:
            say("@@progress " + json.dumps({"event": event, **fields}, ensure_ascii=False))

    source = Input(args.input, args.ffprobe)
    width, height = map(int, args.size.lower().split("x"))
    if width < source.width or height < source.height:
        raise Failure(f"The output ({width}x{height}) must not be smaller than the input "
                      f"({source.width}x{source.height})")
    before = Layout(source.format, source.width, source.height)
    after = Layout(args.encoder[args.encoder.index("-pix_fmt:v") + 1], width, height)
    say(f"Input: {source.width}x{source.height}, {source.format}, {source.rate} fps")
    say(f"Input colors: {source.colors}")
    say(f"Output size: {width}x{height}, {after.name}")
    if source.hdr:
        say(f"Warning: the input is HDR ({source.hdr}); it is processed as SDR and written as "
            "BT.709 SDR, so its colors and brightness will be wrong.", sys.stderr)
    total, exact = source.frames, source.exact
    emit("start", total_frames=total, total_exact=exact)

    torch, VideoSuperRes = libraries(args.device)
    cuda = args.device == "cuda"
    started = time.perf_counter()

    def copied():
        if not cuda:
            return None
        event = torch.cuda.Event()
        event.record()
        return event

    reading = decoder(args.ffmpeg, args.input, source.format)
    programs.append(reading)
    incoming, outgoing = Buffers(before.bytes, cuda), Buffers(after.bytes, cuda)
    threading.Thread(target=read_frames, args=(reading, incoming), daemon=True).start()

    effect = VideoSuperRes(quality=VideoSuperRes.QualityLevel[args.quality], strength=args.strength,
                           image_encoding=VideoSuperRes.ImageEncoding.RGB10A2)
    effect.output_width, effect.output_height = width, height
    effect.load()

    emit("temporary", path=str(Path(args.output).absolute()))
    writing = encoder(args.ffmpeg, args.output, after, source.rate, args.aspect, args.encoder)
    programs.append(writing)
    threading.Thread(target=write_frames, args=(writing, outgoing), daemon=True).start()

    def check() -> None:
        if writing.process.poll() is not None:
            writing.wait()
            raise Failure(f"ffmpeg could not write the video: {writing.last}")

    produced = reported = 0
    reported_at = time.perf_counter()

    def report() -> None:
        nonlocal reported, reported_at
        now = time.perf_counter()
        emit("chunk", produced=produced, frames=produced - reported,
             seconds=round(now - reported_at, 4), total_frames=total, total_exact=exact)
        reported, reported_at = produced, now

    with torch.inference_mode():
        while (buffer := take(incoming.ready, check)) is not None:
            raw = buffer.to(args.device, non_blocking=True)
            incoming.free.put((buffer, copied()) if cuda else (torch.empty_like(buffer), None))
            rgb = to_rgb(raw, before, source.weights, source.full, source.siting)
            # The result is the effect's own memory: read before the next run, on this stream.
            result = torch.from_dlpack(effect.run(pack(rgb)).image)
            frame = from_rgb(unpack(result), after)
            buffer, _ = take(outgoing.free, check)
            buffer.copy_(frame, non_blocking=True)
            outgoing.ready.put((buffer, copied()))
            produced += 1
            if produced == 1 or time.perf_counter() - reported_at >= REPORT_SECONDS:
                report()
    if reading.wait() != 0:
        raise Failure(f"ffmpeg could not read the input: {reading.last}")
    if not produced:
        raise Failure("The input has no frames")
    total, exact = produced, True
    if produced > reported:
        report()
    else:
        emit("chunk", produced=produced, frames=0, seconds=0, total_frames=total, total_exact=True)
    outgoing.ready.put(None)
    if writing.wait() != 0:
        raise Failure(f"ffmpeg could not write the video: {writing.last}")
    effect.close()
    seconds = time.perf_counter() - started
    emit("done", frames=produced, output=args.output, inference_seconds=round(seconds, 3))


def main() -> int:
    args = arguments()
    programs: list[Program] = []

    def clean_up() -> None:
        for program in programs:
            program.stop()
        if len(programs) > 1:               # the encoder had started on the output
            Path(args.output).unlink(missing_ok=True)

    try:
        if args.progress_json:
            watch_cancel()
        upscale(args, programs)
        return 0
    except KeyboardInterrupt:
        clean_up()
        say("Canceled", sys.stderr)
        code = CANCELED
    except Exception as error:
        clean_up()
        if not isinstance(error, Failure):
            traceback.print_exc()
        lines = [line.strip() for line in str(error).splitlines() if line.strip()] or [""]
        name = "Error" if isinstance(error, Failure) else type(error).__name__
        say(f"{name}: {lines[0]}", sys.stderr)
        code = 1
    sys.stdout.flush()
    os._exit(code)                          # without waiting for the threads and the GPU


if __name__ == "__main__":
    sys.exit(main())
