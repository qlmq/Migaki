"""Checks of the RTX VSR task (studio/tasks/rtxvsr).

    .venv\\Scripts\\python.exe tools\\check_rtxvsr.py [--real <the RTX VSR folder>]

No GPU. Without ``--real``: the settings, the command line and what stops a job before the
effect runs. ``--real <folder>`` (its .venv has PyTorch): also runs ``upscale.py`` there from
start to end on the CPU, a stand-in for nvidia-vfx that repeats pixels in its place: the
frames, sizes, colors, file types, errors and the cancel. Uses a temporary data folder.
Prints OK / NG per check.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from checklib import check, finish, need_tools, output_as, run_hidden, scratch

parser = argparse.ArgumentParser()
parser.add_argument("--real", type=Path)
REAL = parser.parse_args().real
PROGRAMS = need_tools("ffmpeg", "ffprobe")
TEMP = scratch("studio-check-rtxvsr-")

from studio import tools  # noqa: E402
from studio.jobs.job import CANCELED, DONE, FAILED, Job, TaskEntry  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.taskkit import params  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

LEVELS = {"BICUBIC", "LOW", "MEDIUM", "HIGH", "ULTRA", "STREAMING_MEDIUM", "STREAMING_ULTRA",
          *(f"{kind}_{level}" for kind in ("DENOISE", "DEBLUR", "HIGHBITRATE")
            for level in ("LOW", "MEDIUM", "HIGH", "ULTRA"))}      # nvidia-vfx 0.2.1.0's
STAND_IN = '''
import enum, os, time
import torch
Level = enum.IntEnum("QualityLevel", %r)

class VideoSuperRes:
    QualityLevel = Level
    ImageEncoding = enum.IntEnum("ImageEncoding", ["RGB8", "RGB10A2"])

    def __init__(self, quality, strength, image_encoding):
        assert image_encoding.name == "RGB10A2" and 0 <= strength <= 1

    def load(self): pass
    def close(self): pass

    def run(self, frame):
        time.sleep(float(os.environ.get("FAKE_DELAY", "0")))
        assert frame.dtype == torch.uint32 and frame.is_contiguous()
        rows = torch.arange(self.output_height) * frame.shape[0] // self.output_height
        columns = torch.arange(self.output_width) * frame.shape[1] // self.output_width
        self.image = frame.view(torch.int32)[rows][:, columns].contiguous().view(torch.uint32)
        return self
''' % sorted(LEVELS)


def ffmpeg(*args: str) -> bytes:
    return subprocess.run([PROGRAMS["ffmpeg"], "-v", "error", "-nostdin", "-y", *args],
                          stdin=subprocess.DEVNULL, capture_output=True, check=True).stdout


def video_stream(path: str) -> dict:
    return json.loads(run_hidden([PROGRAMS["ffprobe"], "-v", "error", "-count_frames",
                                  "-show_streams", "-of", "json", path]))["streams"]


def value_checks(task) -> None:
    values = task.default_values()
    check("the default preset", values["preset"] == "4K: Balanced"
          and task.summary(values).startswith("4K: Balanced · 2160p"), task.summary(values))
    check("tools: folder, Python, ffmpeg",
          [t.name for t in task.tools()] == ["rtxvsr", "rtxvsr_python", "ffmpeg"])
    names = set()
    modes = {c.value: c for c in task.by_name["mode"].choices}
    for mode in modes:
        which = "streaming_level" if mode == "streaming" else "level"
        for choice in task.by_name[which].choices:
            names.add(task.quality_level({**values, "mode": mode, which: choice.value}))
    check("every mode and level is one of nvidia-vfx's, all but bicubic",
          names == LEVELS - {"BICUBIC"}, str(names ^ LEVELS))
    shown = {mode: [name for name in ("level", "streaming_level", "size", "height", "scale")
                    if params.applies(task.by_name[name], {**values, "mode": mode})]
             for mode in modes}
    check("the settings of each mode", shown == {
        "standard": ["level", "size", "height"], "highbitrate": ["level", "size", "height"],
        "streaming": ["streaming_level", "size", "height"], "denoise": ["level"],
        "deblur": ["level"]}, str(shown))
    ready = {**values, "output_size": "3840x2160", "output_aspect": "1:1"}
    command = task.command(ready, "-in.mkv", Path("v.mp4"), "py", Path("."))
    end = command.index("--encoder")
    check("command", command[:2] == ["py", "-u"] and Path(command[2]).is_file()
          and command[command.index("--quality") + 1] == "HIGH"
          and command[end + 1:end + 3] == ["-c:v", "libx264"]
          and "-pix_fmt:v" in command[end:], str(command))
    check("encoder parameters that are not pairs",
          task.problems(values) == [] and len(task.problems(
              {**values, "codec": "hevc_nvenc", "hevc_nvenc_params": "-bf"})) == 1)
    check("summary: the mode when it is not the standard one", "denoise" not in task.summary(values)
          and task.tr("Remove noise (same size)") in task.summary({**values, "mode": "denoise"}),
          task.summary({**values, "mode": "denoise"}))


def run(name: str, clip: Path, values: dict, cancel_at: str = "") -> tuple[Job, list[str], float]:
    """The finished job, its log and the seconds since the cancel (``cancel_at``: "early", a
    second after the start, or "frames", after some of them)."""
    job = output_as(Job(inputs=[str(clip)], tasks=[TaskEntry("rtxvsr", values)]), name,
                    folder=TEMP / "out")
    canceled, lines, at = threading.Event(), [], [0.0]

    def update(current: Job) -> None:
        entry = current.tasks[0]
        if cancel_at == "frames" and not at[0] and entry.frames_done > 20:
            at[0] = time.monotonic()
            canceled.set()

    if cancel_at == "early":
        threading.Timer(1.0, lambda: (at.__setitem__(0, time.monotonic()), canceled.set())).start()
    run_job(job, canceled, update, lambda _job, line: lines.append(line), root=TEMP / "work")
    return job, lines, time.monotonic() - at[0]


def stop_checks(task, clips: dict[str, Path]) -> None:
    """What stops a job early; the Python here has no PyTorch."""
    folder = TEMP / "empty"
    (folder / ".venv" / "Scripts").mkdir(parents=True)
    (folder / ".venv" / "Scripts" / "python.exe").touch()
    tools.save({"rtxvsr": str(folder), "rtxvsr_python": sys.executable, **PROGRAMS})
    values = task.default_values()
    job, lines, _ = run("small", clips["plain"], {**values, "height": 90})
    check("an output smaller than the input", job.status == FAILED and "160x90" in job.error,
          job.error)
    job, lines, _ = run("missing", clips["plain"], {**values, "height": 360})
    check("no PyTorch in the environment", job.status == FAILED and "torch" in job.error
          and "nvidia-vfx" in job.error, job.error)
    broken = TEMP / "broken.mkv"
    broken.write_bytes(b"not a video" * 100)
    job, lines, _ = run("broken", broken, values)
    check("an input that is not a video", job.status == FAILED, job.error)


def likeness(output: str, source: Path, size: str, filters: str = "") -> float:
    """The least PSNR of a frame against the input, scaled as the stand-in does."""
    text = subprocess.run(
        [PROGRAMS["ffmpeg"], "-nostdin", "-hide_banner", "-i", output, "-i", str(source), "-lavfi",
         f"[1:v]{filters}scale={size}:flags=neighbor:out_color_matrix=bt709:out_range=tv,"
         "format=yuv444p10le,setsar=1,settb=1/1000,setpts=N[b];[0:v]scale=out_range=tv,"
         "format=yuv444p10le,setsar=1,settb=1/1000,setpts=N[a];[a][b]psnr=stats_file=-",
         "-f", "null", "-"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout
    found = [float(value) for value in re.findall(r"psnr_avg:([\d.]+|inf)", text)]
    return min(found, default=0.0)


def real_checks(task, clips: dict[str, Path]) -> None:
    package = TEMP / "stand_in" / "nvvfx"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(STAND_IN, encoding="utf-8")
    os.environ["PYTHONPATH"] = str(package.parent)
    tools.save({"rtxvsr": str(REAL), **PROGRAMS})
    command = type(task).command
    type(task).command = lambda self, *args: (
        lambda line: [*line[:3], "--device", "cpu", *line[3:]])(command(self, *args))
    values = {**task.default_values(), "size": "factor", "scale": 2.0}

    def encoded(name: str, **changes) -> dict:
        return {**values, **task.encodings.values(name), **changes}

    jobs = {
        "x264": ("plain", encoded("H.264 x264")),
        "x265-mkv": ("plain", encoded("HEVC x265", container=".mkv")),
        "ffv1": ("plain", encoded("FFV1")),
        "height": ("dvd", encoded("FFV1", size="height", height=960)),
        "factor": ("dvd", encoded("H.264 x264")),
        "odd": ("plain", encoded("H.264 x264", scale=1.003)),
        "same": ("dvd", encoded("FFV1", mode="denoise")),
        "full": ("full", encoded("FFV1", scale=1.0)),
        "rgb": ("rgb", encoded("FFV1", scale=1.0)),
        "dv": ("dv", encoded("FFV1", scale=1.0)),
        "params": ("plain", encoded("H.264 NVENC", h264_nvenc_params="-no-such 1")),
    }
    with ThreadPoolExecutor(4) as pool:
        waiting = {name: pool.submit(run, name, clips[clip], job)
                   for name, (clip, job) in jobs.items()}
    done = {name: future.result() for name, future in waiting.items()}
    expected = {     # size, pixel aspect, format, frames, the least likeness (4:2:0's own loss)
        "x264": (640, 360, "1:1", "yuv420p", 48, 30), "x265-mkv": (640, 360, "1:1", "yuv420p10le", 48, 30),
        "ffv1": (640, 360, "1:1", "yuv420p10le", 48, 33), "height": (1280, 960, "1:1", "yuv420p10le", 30, 33),
        "factor": (1440, 960, "8:9", "yuv420p", 30, 30), "odd": (321, 181, "1:1", "yuv444p", 48, 27),
        "same": (720, 480, "8:9", "yuv420p10le", 30, 33), "full": (320, 180, "1:1", "yuv420p10le", 48, 30),
        "rgb": (320, 180, "1:1", "yuv420p10le", 48, 30), "dv": (720, 480, "8:9", "yuv420p10le", 30, 30)}
    for name, (width, height, aspect, pixels, frames, least) in expected.items():
        job, lines, _ = done[name]
        if job.status != DONE:
            check(name, False, f"{job.error} / {lines[-6:]}")
            continue
        found = video_stream(job.result_path)
        video = found[0]
        facts = (video["width"], video["height"], video.get("sample_aspect_ratio", "1:1"),
                 video["pix_fmt"], int(video["nb_read_frames"]))
        check(f"{name}: size, pixel shape, format, frames",
              facts == (width, height, aspect, pixels, frames), str(facts))
        check(f"{name}: tagged BT.709, limited range", [video.get(key) for key in (
            "color_space", "color_range", "color_primaries", "color_transfer")]
            == ["bt709", "tv", "bt709", "bt709"], str(video))
        rate = "24000/1001" if frames == 48 else "30000/1001"
        check(f"{name}: frame rate and audio", video["avg_frame_rate"] == rate
              and [s["codec_type"] for s in found] == ["video", "audio"],
              f"{video['avg_frame_rate']} {len(found)}")
        clip = jobs[name][0]
        matrix = "scale=in_color_matrix=bt601," if clip in ("dvd", "dv") else ""
        alike = likeness(job.result_path, clips[clip], f"{width}:{height}", matrix)
        check(f"{name}: the same pictures in the same order and colors", alike >= least,
              f"{alike:.1f} dB")
    job = done["params"][0]
    check("params: the encoder's reason", job.status == FAILED and "no-such" in " ".join(
        [job.error, *done["params"][1]]) and "ffmpeg could not write" in job.error, job.error)

    os.environ["FAKE_DELAY"] = "0.05"
    canceled = {"start": run("cancel-start", clips["long"], encoded("H.264 x264"), "early"),
                "middle": run("cancel", clips["long"], encoded("HEVC x265"), "frames")}
    for name, (job, lines, took) in canceled.items():
        left = [p.name for p in (TEMP / "work" / job.id).rglob("*") if p.is_file()]
        check(f"cancel ({name}): soon, nothing left", job.status == CANCELED and took < 4
              and not any("killed" in line for line in lines)
              and not [f for f in left if f.startswith("engine")], f"{job.status} {took:.1f} s {left}")


def main() -> int:
    REGISTRY.load(task_directories())
    task = REGISTRY.get("rtxvsr")
    sound = ["-f", "lavfi", "-i", "sine=r=48000"]
    clips = {name: TEMP / f"{name}.{suffix}" for name, suffix in {
        "plain": "mkv", "dvd": "mpg", "full": "mp4", "rgb": "mkv", "dv": "avi", "long": "mkv"}.items()}
    picture = "testsrc2=s={}:r={}:d={},gblur=1.5"

    def make(name: str, size: str, rate: str, seconds: float, *options: str) -> None:
        ffmpeg("-f", "lavfi", "-i", picture.format(size, rate, seconds), *sound, *options,
               "-t", str(seconds), str(clips[name]))

    film, tv = "24000/1001", "30000/1001"
    tagged = "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709"
    x264 = ["-c:v", "libx264", "-crf", "8", "-pix_fmt", "yuv420p", "-c:a", "aac"]
    make("plain", "320x180", film, 2.002, "-vf", f"scale=out_color_matrix=bt709,{tagged}", *x264)
    make("long", "320x180", film, 30, "-vf", f"scale=out_color_matrix=bt709,{tagged}", *x264)
    make("full", "320x180", film, 2.002, "-vf",
         f"scale=out_color_matrix=bt709:out_range=pc,{tagged}:range=pc", *x264)
    make("rgb", "320x180", film, 2.002, "-c:v", "ffv1", "-pix_fmt", "gbrp", "-c:a", "flac")
    make("dvd", "720x480", tv, 1.001, "-vf", "scale=out_color_matrix=bt601,setsar=8/9",
         "-c:v", "mpeg2video", "-q:v", "1", "-c:a", "ac3")
    make("dv", "720x480", tv, 1.001, "-vf", "scale=out_color_matrix=bt601,setsar=8/9",
         "-c:v", "dvvideo", "-pix_fmt", "yuv411p", "-ac", "2")
    value_checks(task)
    stop_checks(task, clips)
    if REAL:
        real_checks(task, clips)
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
