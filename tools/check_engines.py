"""Checks of the engine tasks (studio/tasks/recavsr, relayvsr, seedvr, swiftvr;
taskkit/engine.py).

    .venv\\Scripts\\python.exe tools\\check_engines.py [--real <folder with the engines>]

No GPU. ``--only`` values, runs or editor: that part; the longest, runs, also as
runs-engines, runs-relayvsr and runs-sizes (they can run at the same time).
tools/test_tasks/fake_vsr_engine.py stands in for each engine's command
line in a fake engine folder (progress lines, a video without audio, failure,
no output, cancel). Uses a temporary data folder and makes a short test clip
with the app's ffmpeg. Prints OK / NG per check.

``--real <folder>``: also passes the task's command lines, for every value
of every choice and switch, to the real engines' own argument parsers (their
venv's Python, in recavsr\\, relayvsr\\, seedvr\\ and swiftvr\\ there, or under their
repositories' names, ReCaVSR\\ ...; torch is imported, no GPU is used), and checks that the task's defaults are the engines'.
RelayVSR also says itself which precisions and ranges go together and how much virtual memory
it needs.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path

from checklib import ROOT, check, finish, output_as, run_hidden, scratch

TEMP = scratch("studio-check-engines-")
FAKE_SCRIPT = ROOT / "tools" / "test_tasks" / "fake_vsr_engine.py"

from studio import media, tools  # noqa: E402
from studio.jobs.job import CANCELED, DONE, FAILED, Job, TaskEntry  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.paths import data_dir  # noqa: E402
from studio.taskkit import encoding, engine, params  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

WORK = TEMP / "work"
ENGINES = {"recavsr": ("ReCaVSR", "inference.py"), "relayvsr": ("RelayVSR", "inference.py"),
           "seedvr": ("SeedVR", "inference.py"), "swiftvr": ("SwiftVR", "scripts/inference.py")}
CLIP_FRAMES = 50
CLIP_SIZE = (64, 44)


def fake_folders() -> dict[str, Path]:
    folders = {}
    for type_id, (name, script) in ENGINES.items():
        folder = TEMP / "engines" / name
        (folder / script).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(FAKE_SCRIPT, folder / script)
        if type_id == "swiftvr":
            (folder / "checkpoints").mkdir(exist_ok=True)
        folders[type_id] = folder
    return folders


def set_tools(folders: dict[str, Path], ffmpeg: str) -> None:
    python = sys.executable.replace("pythonw.exe", "python.exe")
    table = {"ffmpeg": ffmpeg}
    for type_id, folder in folders.items():
        table[type_id] = str(folder)
        table[type_id + "_python"] = python
    data_dir().mkdir(parents=True, exist_ok=True)
    (data_dir() / "tools.json").write_text(json.dumps(table), encoding="utf-8")


def make_clip(ffmpeg: str) -> Path:
    clip = TEMP / "clip.mkv"
    width, height = CLIP_SIZE
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc=size={width}x{height}:rate=24", "-f", "lavfi", "-i",
                    "sine=frequency=500:sample_rate=48000", "-frames:v", str(CLIP_FRAMES),
                    "-t", f"{CLIP_FRAMES / 24:.3f}", "-c:v", "mpeg4", "-c:a", "aac", str(clip)],
                   check=True, stdin=subprocess.DEVNULL)
    return clip


def streams(path: Path) -> list[dict]:
    ffprobe = tools.resolve("ffprobe")
    out = run_hidden([ffprobe, "-v", "error", "-show_entries",
                      "stream=codec_type,width,height", "-of", "json", str(path)])
    return json.loads(out or "{}").get("streams", [])


def run(type_id: str, values: dict, clip: Path, mode: str = "ok", name: str = "out",
        event: threading.Event | None = None) -> Job:
    os.environ["FAKE_ENGINE"] = type_id
    os.environ["FAKE_ENGINE_MODE"] = mode
    os.environ["FAKE_ENGINE_RECORD"] = str(TEMP / f"{name}.args.json")
    job = output_as(Job(inputs=[str(clip)], tasks=[TaskEntry(type_id, values)]), name)
    run_job(job, event or threading.Event(), root=WORK)
    return job


def record_of(job: Job, type_id: str) -> dict:
    """What the fake engine of the job's last run wrote down (its folder may be gone)."""
    path = Path(os.environ["FAKE_ENGINE_RECORD"])
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def running(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
                         stdin=subprocess.DEVNULL).stdout
    return f" {pid} ".encode() in out


# -- values and commands ----------------------------------------------------------------------
def value_checks(tasks: dict) -> None:
    for type_id, task in tasks.items():
        values = task.default_values()
        first = "4K: Balanced"
        check(f"{type_id}: the built-in preset {first}", values["preset"] == first
              and task.summary(values).startswith(first) and values["audio"] is True,
              task.summary(values))
        changed = {**values, "seed": 7} if "seed" in values else {**values, "clip_len": 28}
        check(f"{type_id}: * after a change", task.summary(changed).startswith(first + "*"),
              task.summary(changed))
        check(f"{type_id}: the preset's name is not in the fingerprint",
              task.fingerprint(values) == task.fingerprint({**values, "preset": "x"})
              and task.fingerprint(values) != task.fingerprint(changed))
        check(f"{type_id}: its file type", task.output_extension(values, ".avi") == ".mp4")
        check(f"{type_id}: saved values", task.saved_problems(values) == []
              and task.saved_problems({"nope": 1}) != [] and task.saved_problems({"audio": 1}) != [])
        check(f"{type_id}: tools: folder, Python, ffmpeg",
              [t.name for t in task.tools()] == [type_id, type_id + "_python", "ffmpeg"])

    rec = tasks["recavsr"]
    values = rec.default_values()
    command = rec.command(values, "in.mkv", Path("v.mp4"), "py", Path("."))
    check("recavsr: command", command[:4] == ["py", "-u", "inference.py", "--progress-json"]
          and command[command.index("--video-preset") + 1] == "slow"
          and not any(a.startswith("--dit-offload") or a == "--overwrite" for a in command)
          and command[command.index("--window") + 1:command.index("--window") + 3] == ["22", "40"]
          and compiling(command) == [False, False] and "--scale" not in command
          and "--channels-last-decoder" not in command and "--no-channels-last-decoder" not in command,
          str(command))
    check("recavsr: the four presets", {name: reca_options(rec, preset_values(rec, name))
                                        for name in rec.presets.names()} == RECA_PRESETS,
          str({n: reca_options(rec, preset_values(rec, n)) for n in rec.presets.names()}))
    check("recavsr: a preset leaves the encoding and the audio alone",
          not any(name.startswith(("codec", "libx264", "ffv1", "audio", "container"))
                  for name in rec.presets.values("4K: Balanced")))
    fast = {**values, "compile_blocks": True, "compile_mode": "reduce-overhead"}
    command = rec.command(fast, "in.mkv", Path("v.mp4"), "py", Path("."))
    check("recavsr: int8 never goes with a compiled model", rec.problems(fast) == []
          and compiling(command) == [False, False] and "--compile-mode" not in command,
          str(command))
    command = rec.command({**fast, "compile_decoder": True}, "in.mkv", Path("v.mp4"), "py", Path("."))
    check("recavsr: nor the decoder in int8", compiling(command) == [False, False], str(command))
    command = rec.command({**fast, **BF16}, "in.mkv", Path("v.mp4"), "py", Path("."))
    check("recavsr: bf16: compile as chosen", compiling(command) == [True, False]
          and command[command.index("--compile-mode") + 1] == "reduce-overhead", str(command))
    old = {k: v for k, v in values.items()
           if k not in ("size", "height", "encode_preset", *RECA_INT8)}
    old.update(scale=2.0, compile_blocks=False, compile_decoder=True, preset="Default")
    new = rec.upgrade_values(old)
    command = rec.command(rec.full_values(new), "in.mkv", Path("v.mp4"), "py", Path("."))
    check("recavsr: values saved before the presets keep their meaning",
          rec.saved_problems(new) == [] and command[command.index("--scale") + 1] == "2"
          and "--height" not in command and "int8" not in command
          and compiling(command) == [False, True]
          and rec.summary(new) == "×2 · libx264" and old["compile_blocks"] is False
          and rec.upgrade_values(values) == values, f"{rec.summary(new)} {command}")
    saved_file_checks("recavsr", old, {"size": "factor", "scale": 2.0, "compile_blocks": False,
                                       "compile_decoder": True})
    for saved, want in (("auto", False), ("off", False), ("on", True)):     # until 2026-12-24
        new = rec.upgrade_values({**preset_values(rec, "4K: Quality"), "compile_blocks": saved,
                                  "compile_decoder": saved})
        check(f"recavsr: compiling saved as {saved!r}: {want}", rec.saved_problems(new) == []
              and compiling(rec.command(new, "in.mkv", Path("v.mp4"), "py", Path("."))) == [want] * 2
              and rec.summary(new).startswith("4K: Quality" + ("*" if want else "") + " "), str(new))
    for name, before in RECA_PRESETS.items():       # before INT8 for these two (2026-12-24)
        old = {k: v for k, v in preset_values(rec, name).items()
               if k not in ("lq_proj", "decoder_precision")}
        old |= {"compile_blocks": "auto", "compile_decoder": "auto"}
        new = rec.full_values(rec.upgrade_values(old))
        check(f"recavsr: {name} saved before INT8 for the whole model: runs as it did",
              rec.problems(new) == [] and reca_options(rec, new) == [*before[:3], "bf16", "bf16"]
              and rec.summary(new).startswith(name + ("*" if "Balanced" in name else "") + " "),
              f"{rec.summary(new)} {reca_options(rec, new)}")
        saved_file_checks("recavsr", old, {"preset": name, "lq_proj": "bf16",
                                           "decoder_precision": "bf16"})
    command = rec.command({**values, **BF16, "compile_blocks": False, "decoder": "wan",
                           "channels_last": False}, "in.mkv", Path("v.mp4"), "py", Path("."))
    check("recavsr: compile off and the Wan decoder", compiling(command) == [False, False]
          and "--compile-mode" not in command and "--no-channels-last-decoder" in command
          and command[command.index("--decoder-precision") + 1] == "bf16"
          and values["decoder_precision"] == "int8", str(command))
    check("recavsr: summary", rec.summary(values) == "4K: Balanced · 2160p · H.264 x264"
          and rec.summary({**values, "size": "factor", "scale": 2.5})
          == "4K: Balanced* · ×2.5 · H.264 x264", rec.summary(values))

    swift = tasks["swiftvr"]
    values = swift.default_values()
    command = swift.command(values, "in.mkv", Path("v.mp4"), "py", Path("E:/s"))
    check("swiftvr: 4K: Balanced: height 2160, int8, the fused upsampling, H.264 x264",
          command[:5] == ["py", "-u", str(Path("scripts/inference.py")), "--progress-json",
                          "--input"]
          and command[command.index("--height") + 1] == "2160"
          and not {"--upscale", "--resolution", "--torch_compile"} & set(command)
          and command[command.index("--dit-linear") + 1] == "int8" and "--decoder-fusion" in command
          and command[command.index("--checkpoint") + 1] == str(Path("E:/s/checkpoints"))
          and command[command.index("--video-codec") + 1] == "libx264"
          and command[command.index("--video-preset") + 1] == "slow"
          and not any(a in command for a in ("--quality", "--save-format", "--ffmpeg-preset")),
          str(command))
    command = swift.command({**values, "size": "resolution", "dit_linear": "bf16",
                             "decoder_fusion": False, "torch_compile": True},
                            "in.mkv", Path("v.mp4"), "py", Path("."))
    check("swiftvr: a width and height, bf16, no fusion, torch.compile",
          command[command.index("--resolution") + 1] == "3840x2160"
          and not {"--height", "--upscale", "--decoder-fusion"} & set(command)
          and "--no-decoder-fusion" in command and "--torch_compile" in command
          and command[command.index("--dit-linear") + 1] == "bf16", str(command))
    command = swift.command({**values, "size": "factor", "torch_compile": True},
                            "in.mkv", Path("v.mp4"), "py", Path("."))
    check("swiftvr: a multiple; torch.compile left over from bf16 is not passed with int8",
          command[command.index("--upscale") + 1] == "4" and "--height" not in command
          and "--torch_compile" not in command, str(command))
    check("swiftvr: summary", [swift.summary(v) for v in (
        values, {**values, "size": "resolution"}, {**values, "size": "factor"})] == [
        "4K: Balanced · 2160p · H.264 x264", "4K: Balanced* · 3840x2160 · H.264 x264",
        "4K: Balanced* · ×4 · H.264 x264"], swift.summary(values))
    check("swiftvr: the clip length must be a multiple of 4",
          swift.problems({**values, "clip_len": 26}) != [] and swift.problems(values) == [])
    old = {k: v for k, v in values.items() if not k.startswith(
        ("codec", "container", "encode_preset", "dit_linear", "decoder_fusion",
         *encoding.CODECS))}
    old.update(quality=60, chroma="", x265_preset="", size="factor", preset="Default")
    new = swift.upgrade_values(old)
    full = swift.full_values(new)
    command = swift.command(full, "in.mkv", Path("v.mp4"), "py", Path("."))
    check("swiftvr: values saved before the presets: no preset, bf16 without fusion, the "
          "shared encoding of a new task",
          swift.saved_problems(new) == [] and not {"quality", "chroma", "x265_preset"} & set(new)
          and new["preset"] == "" and full["dit_linear"] == "bf16" and not full["decoder_fusion"]
          and command[command.index("--video-codec") + 1] == "libx264"
          and swift.upgrade_values(values) == values, f"{new} {command}")
    saved_file_checks("swiftvr", old, {"upscale": 4, "preset": ""})
    seed = tasks["seedvr"]
    values = seed.default_values()
    command = seed.command(values, "in.mkv", Path("v.mp4"), "py", Path("E:/s"))
    check("seedvr: a new task: the engine's script, its model folder, no scale", command[:4]
          == ["py", "-u", "inference.py", "--progress-json"] and "--scale" not in command
          and command[command.index("--model-dir") + 1] == str(Path("E:/s/ckpts"))
          and values["preset"] == "4K: Balanced", str(command))
    found = {name: seed_options(seed, preset_values(seed, name)) for name in seed.presets.names()}
    check("seedvr: the four presets", found == SEED_PRESETS, str(found))
    for name in SEED_PRESETS:       # before INT8 (2026-12-24), when Balanced was the 3B model
        model = "7b" if "Quality" in name else "3b"
        old = {**preset_values(seed, name), "model": model, "vae_dtype": "fp16"}
        del old["dit_linear"]
        new = seed.full_values(seed.upgrade_values(old))
        check(f"seedvr: {name} saved before INT8: runs as it did",
              seed.saved_problems(new) == [] and seed_options(seed, new)
              == [SEED_PRESETS[name][0], model, "fp16", "bf16", *SEED_COMMON]
              and seed.upgrade_values(values) == values
              and seed.summary(new).startswith(name + "* "),
              f"{seed.summary(new)} {seed_options(seed, new)}")
        saved_file_checks("seedvr", old, {"preset": name, "model": model, "vae_dtype": "fp16",
                                          "dit_linear": "bf16"})
    command = seed.command({**values, "size": "factor", "scale": 2.5}, "in.mkv", Path("v.mp4"),
                           "py", Path("."))
    check("seedvr: a multiple", command[command.index("--scale") + 1] == "2.5"
          and "--height" not in command, str(command))
    check("seedvr: summary", [seed.summary(v) for v in (values, {**values, "size": "factor"})]
          == ["4K: Balanced · 2160p · H.264 x264", "4K: Balanced* · ×2 · H.264 x264"])
    check("seedvr: overlaps of at most half a window and a quarter of a tile",
          [len(seed.problems({**values, **change})) for change in (
              {}, {"window": 6}, {"window": 5}, {"vae_tile_overlap": 224},
              {"vae_tile_overlap": 232})] == [0, 0, 1, 0, 1])
    relay = tasks["relayvsr"]
    values = relay.default_values()
    model = {**values, "size": "model"}
    summaries = [relay.summary(v) for v in (values, model, {**model, "model_scale": "2"})]
    check("relayvsr: summary", summaries == ["4K: Balanced · 2160p · H.264 x264",
                                             "4K: Balanced* · ×4 · H.264 x264",
                                             "4K: Balanced* · ×2 · H.264 x264"], str(summaries))
    command = relay.command({**model, "model_scale": "2"}, "in.mkv", Path("v.mp4"), "py", Path("."))
    check("relayvsr: the model's scale: no height", "--height" not in command
          and command[command.index("--model-scale") + 1] == "2", str(command))
    check("relayvsr: the height must be a multiple of 4", relay.problems(values) == []
          and relay.problems({**values, "height": 1082}) != []
          and relay.problems({**model, "height": 1082}) == [])
    for level, (interval, attention_range, now) in RELAY_LEVELS_BEFORE.items():
        ran = [str(interval), *RELAY_LEVELS[level][1:5], attention_range, "full", "decode"]
        # Before the heights (2026-12-21).
        old = {k: v for k, v in preset_values(relay, f"FHD: {level}").items()
               if k not in ("size", "height", "model_scale", "encode_preset",
                            "wan_attention_range", "flash_overlap")}
        old |= {"preset": level, "window_size": interval, "flash_attention_range": attention_range}
        new = relay.upgrade_values(old)
        command = relay.command(relay.full_values(new), "in.mkv", Path("v.mp4"), "py", Path("."))
        check(f"relayvsr: {level} saved before the heights: 4x with its values",
              relay.saved_problems(new) == [] and "--height" not in command
              and command[command.index("--model-scale") + 1] == "4"
              and options_of(relay, relay.full_values(new)) == ran
              and relay.summary(new) == "×4 · libx264" and "size" not in old
              and relay.upgrade_values(values) == values, f"{relay.summary(new)} {command}")
        saved_file_checks("relayvsr", old, {"size": "model", "model_scale": "4", "preset": "",
                                            "window_size": interval})
        # Before the shared ranges (2026-12-24): as it ran then, the preset marked changed.
        name, now = f"4K: {level}", now and f"4K: {now}"
        old = {k: v for k, v in preset_values(relay, name).items()
               if k not in ("wan_attention_range", "flash_overlap")}
        old |= {"window_size": interval, "flash_attention_range": attention_range}
        new = relay.full_values(relay.upgrade_values(old))
        start = f"{now}{'' if level == 'Quality' else '*'} · " if now else ""
        check(f"relayvsr: {name} saved before the shared ranges: runs as it did",
              relay.problems(new) == [] and options_of(relay, new) == ran
              and relay.summary(new) == start + "2160p · H.264 x264",
              f"{relay.summary(new)} {options_of(relay, new)}")
        saved_file_checks("relayvsr", old, {"preset": now, "wan_attention_range": "full",
                                            "flash_overlap": "decode", "window_size": interval})
    relay_name_checks(relay)
    shared = preset_values(relay, "4K: Balanced")
    check("relayvsr: the shared range needs int8 (the small model's; the large one's is left out)",
          relay.problems(shared) == []
          and relay.problems({**shared, "flash_linear": "bf16"}) != []
          and relay.problems({**shared, "flash_attention": "bf16"}) != []
          and [(relay.problems(v), options_of(relay, v)[6]) for v in (
              shared, {**shared, "wan_linear": "bf16"}, {**shared, "wan_attention": "bf16"},
              {**shared, "wan_linear": "bf16", "wan_attention": "bf16"})]
          == [([], "tile"), ([], "full"), ([], "full"), ([], "full")])
    check("relayvsr: the six presets", {name: options_of(relay, preset_values(relay, name))
                                          for name in relay.presets.names()} == RELAY_LEVELS_AT,
          str({n: options_of(relay, preset_values(relay, n)) for n in relay.presets.names()}))
    check("relayvsr: their heights, the model on auto", {
        name: (v["size"], v["height"], v["model_scale"]) for name in relay.presets.names()
        for v in (relay.presets.values(name),)}
        == {n: ("height", 1080 if n.startswith("FHD") else 2160, "auto") for n in RELAY_LEVELS_AT})
    check("encoding: 4:4:4 at the same depth for an odd size", [
        encoding.full_chroma(*pair) for pair in (
            ("libx264", "yuv420p"), ("libx264", "yuv422p10le"), ("libx265", "yuv420p"),
            ("h264_nvenc", "yuv420p"), ("hevc_nvenc", "yuv420p10le"), ("av1_nvenc", "yuv420p"),
            ("ffv1", "yuv420p10le"))] == ["yuv444p", "yuv444p10le", "yuv444p10le", "yuv444p",
                                          None, None, "yuv444p10le"])
    check("relayvsr: a preset leaves the encoding and the audio alone",
          relay.summary({**values, "codec": "ffv1", "audio": False})
          == "4K: Balanced · 2160p · H.264 x264*"
          and not any(name.startswith(("codec", "libx264", "ffv1", "audio"))
                      for name in relay.presets.values("4K: Balanced")))
    command = relay.command(values, "in.mkv", Path("v.mp4"), "py", Path("."))
    check("relayvsr: command", command[:4] == ["py", "-u", "inference.py", "--progress-json"]
          and command[command.index("--video-codec") + 1] == "libx264"
          and command[command.index("--video-tune") + 1] == "film"
          and "--x264-params=aq-mode=3:bframes=8" in command and "--audio-fallback" not in command
          and command[command.index("--video-quality") + 1] == "16"
          and command[command.index("--dtype") + 1] == "bf16"
          and not any(a.startswith("--wan-offload") for a in command), str(command))
    lossless = {**values, "codec": "ffv1"}
    command = relay.command(lossless, "in.mkv", Path("v.mkv"), "py", Path("."))
    check("relayvsr: ffv1: the engine writes the file type (.mp4, or .mkv when chosen), no "
          "quality or preset", relay.video_name(lossless) == "engine.mp4"
          and relay.video_name({**lossless, "container": ".mkv"}) == "engine.mkv"
          and relay.video_name(values) == "engine.mp4" and "--video-quality" not in command
          and "--video-preset" not in command
          and command[command.index("--video-pix-fmt") + 1] == "yuv420p10le", str(command))


def relay_name_checks(relay) -> None:
    """Tasks saved with a preset of before 2026-12-31: they run the same, the interval's level now
    is their name."""
    for size, height in (("FHD", 1080), ("4K", 2160)):
        for level, (interval, _, now) in RELAY_LEVELS_BEFORE.items():
            name, now = f"{size}: {level}", now and f"{size}: {now}"
            old = {**preset_values(relay, name), "window_size": interval}
            new = relay.upgrade_values(old)
            rest = f"{height}p · H.264 x264"
            check(f"relayvsr: {name} with an interval of {interval}: {now or 'no name'} now",
                  new == {**old, "preset": now} and relay.upgrade_values(new) == new
                  and relay.saved_problems(new) == []
                  and options_of(relay, new) == [str(interval), *RELAY_LEVELS[level][1:]]
                  and relay.summary(new) == (f"{now} · " if now else "") + rest, relay.summary(new))
            saved_file_checks("relayvsr", old, new)
            changed = relay.upgrade_values({**old, "seed": 7})
            check(f"relayvsr: {name}, changed further: still marked", changed["seed"] == 7
                  and relay.summary(changed) == (f"{now}* · " if now else "") + rest,
                  relay.summary(changed))
            other = {**old, "window_size": 40}                  # one that no preset had
            check(f"relayvsr: {name} with another interval keeps its name",
                  relay.upgrade_values(other) == other)
    for name in relay.presets.names():
        values = preset_values(relay, name)
        check(f"relayvsr: {name} of now stays as it is", relay.upgrade_values(values) == values)
        for own in ("Mine", f"{name} (mine)"):
            mine = [{**values, "preset": own, "window_size": interval} for interval in (16, 24, 32)]
            check(f"relayvsr: a preset of the user's keeps its name: {own}",
                  [relay.upgrade_values(v) for v in mine] == mine)
        del values["preset"]
        check(f"relayvsr: {name} without its name gets none", relay.upgrade_values(values) == values)


# What each preset passes (RelayVSR's own levels).
RELAY_LEVELS = {
    "Quality": ["16", "bf16", "bf16", "bf16", "bf16", "full", "full", "decode"],
    "Balanced": ["16", "int8", "int8", "int8", "int8", "tile", "tile", "reuse"],
    "Performance": ["24", "int8", "int8", "int8", "int8", "tile", "tile", "reuse"],
}
# Each level's interval until 2026-12-31, the small model's range until 2026-12-24, and the level
# that has this interval now.
RELAY_LEVELS_BEFORE = {"Quality": (16, "full", "Quality"), "Balanced": (24, "medium", "Performance"),
                       "Performance": (32, "narrow", "")}
RELAY_LEVELS_AT = {f"{size}: {level}": options for size in ("FHD", "4K")
                   for level, options in RELAY_LEVELS.items()}


BF16 = {"dit_linear": "bf16", "dit_attention": "bf16"}
RECA_INT8 = ("dit_linear", "dit_attention", "lq_proj", "decoder_precision")
# --height and the four precisions (none compiles).
RECA_PRESETS = {
    "FHD: Quality": ["1080", *["bf16"] * 4], "FHD: Balanced": ["1080", *["int8"] * 4],
    "4K: Quality": ["2160", *["bf16"] * 4], "4K: Balanced": ["2160", *["int8"] * 4],
}


# --height, --model and the two precisions; then what all of them share.
SEED_COMMON = ["wavelet", "21", "3", "3", "896", "64", "666"]
SEED_PRESETS = {
    "FHD: Quality": ["1080", "7b", "fp16-fast", "fp16", *SEED_COMMON],
    "FHD: Balanced": ["1080", "7b", "int8", "int8", *SEED_COMMON],
    "4K: Quality": ["2160", "7b", "fp16-fast", "fp16", *SEED_COMMON],
    "4K: Balanced": ["2160", "7b", "int8", "int8", *SEED_COMMON],
}


def seed_options(task, values: dict) -> list[str]:
    command = task.command(values, "in.mkv", Path("v.mp4"), "py", Path("."))
    return [command[command.index(option) + 1] for option in (
        "--height", "--model", "--vae-dtype", "--dit-linear", "--color-fix", "--window",
        "--overlap", "--windows", "--vae-tile", "--vae-tile-overlap", "--seed")]


def reca_options(task, values: dict) -> list[str]:
    command = task.command(values, "in.mkv", Path("v.mp4"), "py", Path("."))
    return [command[command.index(option) + 1]
            for option in ("--height", *("--" + name.replace("_", "-") for name in RECA_INT8))] + [
            a for a in command if a.startswith("--compile") or a == "--scale"]


def compiling(command: list[str]) -> list[bool]:
    """Whether ReCaVSR's model and decoder are compiled; it is always said which."""
    return [{(True, False): True, (False, True): False}[
        f"--compile-{part}" in command, f"--no-compile-{part}" in command]
        for part in ("blocks", "decoder")]


def saved_file_checks(type_id: str, old: dict, wanted: dict) -> None:
    """A queue and a workflow with values of the earlier form are read, not set aside."""
    from studio.jobs import store
    from studio.jobs.workflows import Workflow, WorkflowStore

    job = Job(inputs=["a.mkv"], tasks=[TaskEntry(type_id, dict(old))])
    store.save_queue([job])
    jobs = store.load_queue()
    first = WorkflowStore()
    first.workflows = [Workflow("Old", [TaskEntry(type_id, dict(old))])]
    first.save()
    flows = WorkflowStore().workflows
    found = [t.values for item in (*jobs, *flows) for t in item.tasks]
    check(f"{type_id}: an earlier queue and workflow are read", len(found) == 2 and all(
        {k: v[k] for k in wanted} == wanted for v in found), str(found))
    store.queue_file().unlink(missing_ok=True)
    first.workflows = []
    first.save()


def preset_values(task, name: str) -> dict:
    return {**task.default_values(), **task.presets.values(name), "preset": name}


def options_of(task, values: dict) -> list[str]:
    command = task.command(values, "in.mkv", Path("v.mp4"), "py", Path("."))
    return [command[command.index(option) + 1] for option in
            ("--window-size", "--flash-attention", "--wan-linear", "--flash-linear",
             "--wan-attention", "--flash-attention-range", "--wan-attention-range",
             "--flash-overlap")]


# -- runs with the fake engines -----------------------------------------------------------------
def run_checks(tasks: dict, folders: dict[str, Path], clip: Path) -> None:
    out_size = (256, 176)
    os.environ["STUDIO_ENV_CHECK"] = "from the app"
    for type_id, task in tasks.items():
        values = task.default_values()
        values["height"] = 176                     # (4x; the default is 4K)
        job = run(type_id, values, clip, name=f"{type_id}-ok")
        entry = job.tasks[0]
        check(f"{type_id}: done", job.status == DONE, job.error)
        out = Path(job.result_path or "")
        found = streams(out) if out.is_file() else []
        video = [s for s in found if s["codec_type"] == "video"]
        check(f"{type_id}: the engine's video with the input's audio",
              out.suffix == ".mp4" and len(video) == 1
              and (video[0]["width"], video[0]["height"]) == out_size
              and [s["codec_type"] for s in found].count("audio") == 1, str(found))
        record = record_of(job, type_id)
        check(f"{type_id}: run in the engine folder, TEMP in the task's folder",
              record and Path(record["cwd"]) == folders[type_id]
              and Path(record["env"]["TEMP"]) == WORK / job.id / type_id
              and record["env"]["PYTHONUNBUFFERED"] == "1"
              and record["env"]["TORCHINDUCTOR_CACHE_DIR"], str(record.get("env")))
        check(f"{type_id}: frames counted", entry.frames == CLIP_FRAMES, f"{entry.frames}")
        check(f"{type_id}: the engine's video is removed after the copy",
              not (WORK / job.id / type_id / task.video_name(values)).exists())
        if type_id == "swiftvr":
            check("swiftvr: PYTHONPATH is the engine folder",
                  record["env"]["PYTHONPATH"] == str(folders[type_id]))
        check(f"{type_id}: the JSON lines are not in the log, the summary is",
              not any("@@progress" in line for line in job.log)
              and any("50 frames, inference 5.0 s (10.00 fps), VRAM peak 12.34 GiB" in line
                      for line in job.log), str(job.log[-12:]))

        job = run(type_id, {**values, "audio": False}, clip, name=f"{type_id}-mute")
        found = streams(Path(job.result_path or "x")) if job.status == DONE else []
        check(f"{type_id}: audio off: video only", job.status == DONE
              and [s["codec_type"] for s in found] == ["video"], f"{job.error} {found}")

        job = run(type_id, values, clip, mode="fail", name=f"{type_id}-fail")
        check(f"{type_id}: fail: failed with the exit code and the reason, not the encoder's "
              "warning after it", job.status == FAILED
              and job.error.endswith("exit code 3: RuntimeError: fake failure")
              and all(any(part in line for line in job.log)
                      for part in ("fake failure", "x265 [warning]")), job.error)
        job = run(type_id, values, clip, mode="noout", name=f"{type_id}-noout")
        check(f"{type_id}: no video: failed", job.status == FAILED and "no video" in job.error,
              job.error)

        event = threading.Event()
        holder: list[Job] = []
        thread = threading.Thread(target=lambda: holder.append(
            run(type_id, values, clip, "hang", f"{type_id}-cancel", event)))
        thread.start()
        time.sleep(2.0)
        begin = time.monotonic()
        event.set()
        thread.join(30)
        took = time.monotonic() - begin
        job = holder[0] if holder else None
        pid = record_of(job, type_id).get("pid", 0) if job else 0
        check(f"{type_id}: cancel in {took:.1f} s, the engine is gone",
              job is not None and job.status == CANCELED and took < 3 and pid
              and not running(pid), f"{job and job.status} pid {pid}")
        if job is not None:
            check(f"{type_id}: it ended by itself (130) and left no temporary file",
                  any("exit code 130" in line for line in job.log)
                  and not list((WORK / job.id / type_id).glob("*")), str(job.log[-6:]))


def size_run_checks(tasks: dict, folders: dict[str, Path], clip: Path) -> None:
    """Odd output sizes, audio that starts before the video, an engine that is not set."""
    recavsr_run_checks(tasks["recavsr"], clip)
    # SwiftVR at a width and height with an odd side: 4:4:4, said in the log.
    values = {**tasks["swiftvr"].default_values(), "size": "resolution", "width": 255,
              "height": 176}
    job = run("swiftvr", values, clip, name="swiftvr-odd")
    args = record_of(job, "swiftvr")["args"]
    video = streams(Path(job.result_path or "x"))[:1] if job.status == DONE else []
    check("swiftvr: an odd output: 4:4:4, said in the log; the width and height as given",
          job.status == DONE and args[args.index("--video-pix-fmt") + 1] == "yuv444p"
          and args[args.index("--resolution") + 1] == "255x176"
          and [(s["width"], s["height"]) for s in video] == [(255, 176)]
          and any("255x176" in line and "yuv444p" in line for line in job.log),
          f"{job.error} {args} {video}")

    # SeedVR2 the same, at a multiple of the input.
    values = {**tasks["seedvr"].default_values(), "size": "factor", "scale": 1.25}
    job = run("seedvr", values, clip, name="seedvr-odd")
    args = record_of(job, "seedvr")["args"]
    check("seedvr: an odd output: 4:4:4", job.status == DONE
          and args[args.index("--video-pix-fmt") + 1].startswith("yuv444")
          and any("80x55 (an odd side)" in line for line in job.log), f"{job.error} {args}")
    # SwiftVR at an odd height: the width from the aspect ratio (64x44 at 175 = 254.5 -> 254).
    values = {**tasks["swiftvr"].default_values(), "height": 175}
    job = run("swiftvr", values, clip, name="swiftvr-odd-height")
    args = record_of(job, "swiftvr")["args"]
    video = streams(Path(job.result_path or "x"))[:1] if job.status == DONE else []
    check("swiftvr: an odd height: 254x175, 4:4:4",
          job.status == DONE and args[args.index("--height") + 1] == "175"
          and args[args.index("--video-pix-fmt") + 1] == "yuv444p"
          and [(s["width"], s["height"]) for s in video] == [(254, 175)],
          f"{job.error} {args} {video}")

    # An output with an odd side (64x44 at 1.25 = 80x55).
    values = {**tasks["recavsr"].default_values(), "size": "factor", "scale": 1.25}
    job = run("recavsr", values, clip, name="recavsr-odd")
    args = record_of(job, "recavsr")["args"]
    check("recavsr: an odd output: 4:4:4 instead of 4:2:0, said in the log", job.status == DONE
          and args[args.index("--video-pix-fmt") + 1] == "yuv444p"
          and any("80x55" in line and "yuv444p" in line for line in job.log)
          and job.tasks[0].values["libx264_format"] == "yuv420p", f"{job.error} {args}")
    job = run("recavsr", {**values, "codec": "hevc_nvenc"}, clip, name="recavsr-odd-nvenc")
    check("recavsr: an odd output with hevc_nvenc: refused before the engine starts",
          job.status == FAILED and "80x55" in job.error and not record_of(job, "recavsr"),
          job.error)
    wide = TEMP / "wide.mkv"                       # 4:3 pixels: 64x44 shown as 85.3x44
    subprocess.run([tools.resolve("ffmpeg"), "-v", "error", "-y", "-i", str(clip), "-vf",
                    "setsar=4/3", "-c:v", "mpeg4", "-c:a", "copy", str(wide)], check=True,
                   stdin=subprocess.DEVNULL)
    for height, size, pixels in ((176, (342, 176), "yuv420p"), (55, (106, 55), "yuv444p")):
        job = run("recavsr", {**values, "size": "height", "height": height}, wide,
                  name=f"recavsr-wide-{height}")
        args = record_of(job, "recavsr")["args"]
        video = streams(Path(job.result_path or "x"))[:1] if job.status == DONE else []
        check(f"recavsr: height {height} of a 4:3-pixel input: {size[0]}x{size[1]}, {pixels}",
              [(s["width"], s["height"]) for s in video] == [size]
              and output_size(tasks["recavsr"], str(wide), height) == size
              and args[args.index("--video-pix-fmt") + 1] == pixels, f"{job.error} {video}")

    # Audio that starts before the video keeps its place relative to the first frame.
    late = TEMP / "late.mkv"
    ffmpeg = tools.resolve("ffmpeg")
    subprocess.run([ffmpeg, "-v", "error", "-y", "-itsoffset", "0.5", "-i", str(clip),
                    "-f", "lavfi", "-i", "aevalsrc='if(gte(t,1),0.5*sin(2*PI*1000*t),0)':s=48000:d=2",
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", str(late)],
                   check=True, stdin=subprocess.DEVNULL)
    for container in (".mkv", ".mp4"):
        late_checks(tasks["relayvsr"], late, container)

    set_tools({}, tools.resolve("ffmpeg") or "")
    job = run("relayvsr", tasks["relayvsr"].default_values(), clip, name="relayvsr-none")
    check("no engine: refused before it starts, with how to set it up", job.status == FAILED
          and "relayvsr" in job.error and job.tasks[0].started is None, job.error)
    set_tools(folders, tools.resolve("ffmpeg") or "")


def late_checks(relay, late: Path, container: str) -> None:
    """``late``: its video starts at 0.5 s, a tone at 1 s: 0.5 s after the first frame in the
    output too (.mp4 skips the sound before the video, so both of its streams start at 0)."""
    job = run("relayvsr", {**relay.default_values(), "height": 176, "container": container}, late,
              name="relayvsr-late")
    after = None
    if job.status == DONE:
        out = run_hidden([tools.resolve("ffprobe"), "-v", "error", "-select_streams", "v",
                          "-show_entries", "stream=start_time", "-of", "csv=p=0",
                          job.result_path])
        log = subprocess.run([tools.resolve("ffmpeg"), "-hide_banner", "-i", job.result_path,
                              "-af", "aresample=async=1:first_pts=0,silencedetect=n=-30dB:d=0.1",
                              "-vn", "-f", "null", "-"],
                             capture_output=True, text=True, stdin=subprocess.DEVNULL).stderr
        tone = re.search(r"silence_end: ([\d.]+)", log)
        after = float(tone[1]) - float(out.split()[0].strip(",")) if tone else None
    check(f"audio before the video ({container}): the tone still 0.5 s after the first frame",
          after is not None and abs(after - 0.5) < 0.03, f"{job.error} {after}")


def relay_run_checks(relay, clip: Path) -> None:
    """Progress and cancel by FlashVSR+'s agreement (engine.JsonProgress)."""
    values = {**preset_values(relay, "FHD: Quality"), "height": 176}
    seen = progress_of(relay, values, clip, "ok")
    chunks = [s for s in seen if s["done"]]
    check("relayvsr: preparing until the first window is out", seen[0]["stage"] != ""
          and all("Preparing" in s["stage"] or s["stage"] == "Starting"
                  for s in seen[:seen.index(chunks[0])]) and seen[1]["total"] == CLIP_FRAMES,
          str(seen[:3]))
    check("relayvsr: windows of 16, then 15 frames", [s["done"] for s in chunks[:4]]
          == [16, 31, 46, 50] and all(s["stage"] == "" for s in chunks[:3]), str(chunks))
    check("relayvsr: after the last window: encoding what is left, until it is done",
          chunks[3]["stage"] == "Encoding the last frames" and chunks[4]["stage"] == "",
          str(chunks[3:]))
    check("relayvsr: the first window is not in the speed", chunks[0]["fps"] is None
          and all(abs(s["fps"] - 10) < 0.01 for s in chunks[1:4]), str(chunks))
    seen = progress_of(relay, values, clip, "estimate")
    check("relayvsr: a total that was too low grows with the frames",
          seen[1]["total"] == 20 and all((s["done"] or 0) <= (s["total"] or 10 ** 9)
                                         for s in seen), str(seen))

    job = run("relayvsr", {**values, "codec": "ffv1"}, clip, name="relayvsr-ffv1")
    out = streams(Path(job.result_path)) if job.status == DONE else []
    check("relayvsr: ffv1", job.status == DONE and len(out) == 2
          and record_of(job, "relayvsr")["args"][-5:] == ["--video-pix-fmt", "yuv420p10le",
                                                          "--video-threads", "0", "--overwrite"],
          f"{job.error} {out}")

    container_checks(relay, values, clip)

    saved, engine.CANCEL_TIMEOUT = engine.CANCEL_TIMEOUT, 1.0
    event = threading.Event()
    threading.Timer(2.0, event.set).start()
    job = run("relayvsr", values, clip, "stuck", "relayvsr-stuck", event)
    engine.CANCEL_TIMEOUT = saved
    check("relayvsr: a cancel it ignores: killed, its temporary file removed",
          job.status == CANCELED and any("killed" in line for line in job.log)
          and not list((WORK / job.id / "relayvsr").glob("*"))
          and not running(record_of(job, "relayvsr")["pid"]), f"{job.status} {job.log[-4:]}")


def container_checks(relay, values: dict, clip: Path) -> None:
    """The output's file type, and what is checked before the engine starts."""
    ffmpeg = tools.resolve("ffmpeg")

    def pictures(path: str) -> str:
        return subprocess.run([ffmpeg, "-v", "error", "-i", path, "-map", "0:v", "-f", "md5", "-"],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout

    found = {}
    for codec in ("ffv1", "libx264"):
        for container in (".mkv", ".mp4"):
            job = run("relayvsr", {**values, "codec": codec, "container": container}, clip,
                      name=f"type-{codec}")
            out = Path(job.result_path or "x")
            kinds = [s["codec_type"] for s in streams(out)] if job.status == DONE else []
            args = record_of(job, "relayvsr").get("args", [])
            written = Path(args[args.index("--output") + 1]).suffix if "--output" in args else ""
            check(f"file type: {codec} in {container}, with the audio, written so by the engine",
                  out.suffix == container and written == container
                  and kinds == ["video", "audio"], f"{job.error} {kinds} {written}")
            found[codec, container] = pictures(str(out))
    check("file type: the same pictures in both", all(found.values())
          and all(found[c, ".mkv"] == found[c, ".mp4"] for c in ("ffv1", "libx264")), str(found))

    os.environ["FAKE_ENGINE"], os.environ["FAKE_ENGINE_MODE"] = "relayvsr", "ok"
    lpcm = TEMP / "lpcm.vob"          # DVD LPCM: neither type holds it
    subprocess.run([ffmpeg, "-v", "quiet", "-y", "-i", str(clip), "-ar", "48000", "-ac", "2",
                    "-c:v", "mpeg2video", "-r", "25", "-c:a", "pcm_s16be", str(lpcm)],
                   check=True, stdin=subprocess.DEVNULL)
    for container in (".mkv", ".mp4"):
        job = run("relayvsr", {**values, "container": container}, lpcm, name=f"lpcm-{container[1:]}")
        check(f"file type: audio {container} cannot hold: refused before the engine starts",
              job.status == FAILED and "pcm_dvd" in job.error and container in job.error
              and not record_of(job, "relayvsr"), job.error)
    for container, fallback, wanted in ((".mkv", "flac", "flac"), (".mp4", "aac", "aac"),
                                        (".mp4", "pcm", "pcm_s16le")):
        job = run("relayvsr", {**values, "container": container, "audio_fallback": fallback}, lpcm,
                  name=f"lpcm-{fallback}")
        got = [t.codec for t in media.audio_tracks(job.result_path)] if job.result_path else []
        check(f"file type: audio {container} cannot hold, converted: {wanted}", job.status == DONE
              and got == [wanted] and any("pcm_dvd" in line and "converted" in line
                                          for line in job.log), f"{job.error} {got}")
    mixed = TEMP / "mixed.mkv"        # AAC and TrueHD: .mp4 holds the first only
    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(clip), "-i", str(clip), "-map", "0:v",
                    "-map", "0:a", "-map", "1:a", "-c:v", "copy", "-c:a:0", "copy", "-c:a:1",
                    "truehd", "-strict", "-2", str(mixed)], check=True, stdin=subprocess.DEVNULL)
    job = run("relayvsr", {**values, "container": ".mp4", "audio_fallback": "alac"}, mixed,
              name="mixed")
    got = [t.codec for t in media.audio_tracks(job.result_path)] if job.result_path else []
    check("file type: only the track it cannot hold is converted", got == ["aac", "alac"],
          f"{job.error} {got}")
    job = run("relayvsr", {**values, "audio": False}, lpcm, name="lpcm-mute")
    check("file type: without the audio it runs", job.status == DONE, job.error)


def output_size(task, source: str, height: int) -> tuple[int, int]:
    """The size the task expects for a height (what decides on 4:4:4)."""
    module = sys.modules[type(task).__module__]
    return module.output_size(media.probe_video(source), {"size": "height", "height": height})


def recavsr_run_checks(reca, clip: Path) -> None:
    values = {**reca.default_values(), "height": 176}
    chunks = [s for s in progress_of(reca, values, clip, "ok") if s["done"]]
    check("recavsr: blocks of 21, then 8 frames; one slow later block does not set the speed",
          [s["done"] for s in chunks[:5]] == [21, 29, 37, 45, 50] and chunks[0]["fps"] is None
          and all(abs(s["fps"] - 10) < 0.01 for s in chunks[2:5]), str(chunks))


def progress_of(task, values: dict, clip: Path, mode: str) -> list[dict]:
    """The progress the task reports in a run of the fake engine (up to the audio copy)."""
    from studio.taskkit.base import RunContext

    os.environ["FAKE_ENGINE"], os.environ["FAKE_ENGINE_MODE"] = task.id, mode
    seen: list[dict] = []
    folder = TEMP / f"progress-{task.id}-{mode}"
    folder.mkdir()
    context = RunContext(
        inputs=[clip], output=folder / "out.mkv", work_dir=folder, values=values,
        canceled=threading.Event(), log=lambda _line: None, env=dict(os.environ),
        report=lambda done=None, total=None, fps=None, stage=None, frames=True: seen.append(
            {"done": done, "total": total, "fps": fps, "stage": stage}),
        destination=folder / "out.mkv")
    task.run(context)
    return seen


def editor_checks(tasks: dict) -> None:
    from PySide6.QtWidgets import QApplication

    if QApplication.instance() is None:
        QApplication([])
    swift = tasks["swiftvr"]
    editor = swift.create_editor(None)
    editor.set_values(swift.default_values())
    shown = {name for name, row in editor.rows.items() if not row[1].isHidden()}
    check("swiftvr: 4K: Balanced: the height alone, no torch.compile with int8",
          {"height", "clip_len", "dit_linear", "decoder_fusion"} <= shown
          and not {"width", "upscale", "torch_compile"} & shown, str(shown))
    combo = editor.preset_row.combo
    combo.setCurrentIndex(combo.findData("FHD: Quality"))
    editor._apply_preset()
    shown = {name for name, row in editor.rows.items() if not row[1].isHidden()}
    check("swiftvr: FHD: Quality: 1080, bf16 without fusion, torch.compile shown",
          editor.values["height"] == 1080 and editor.values["dit_linear"] == "bf16"
          and editor.values["decoder_fusion"] is False and "torch_compile" in shown, str(shown))
    editor.set_values({**swift.default_values(), "size": "factor"})
    shown = {name for name, row in editor.rows.items() if not row[1].isHidden()}
    check("swiftvr: width and height hidden for a multiple",
          not {"width", "height"} & shown and "upscale" in shown, str(shown))
    reca = tasks["recavsr"]
    editor = reca.create_editor(None)
    editor.set_values(reca.default_values())
    shown = {name for name, row in editor.rows.items() if not row[1].isHidden()}
    check("recavsr: 4K: Balanced: height, no scale, and no compiling with int8",
          {"height", *RECA_INT8} <= shown and not
          {"scale", "compile_blocks", "compile_decoder", "compile_mode"} & shown, str(shown))
    editor.set_values({**reca.default_values(), "decoder": "wan"})
    check("recavsr: the Wan decoder: no precision", editor.rows["decoder_precision"][1].isHidden()
          and not editor.rows["lq_proj"][1].isHidden())
    editor.set_values(reca.default_values())
    combo = editor.preset_row.combo
    combo.setCurrentIndex(combo.findData("FHD: Quality"))
    editor._apply_preset()
    shown = {name for name, row in editor.rows.items() if not row[1].isHidden()}
    check("recavsr: FHD: Quality: 1080 and the compile choice", editor.values["height"] == 1080
          and editor.values["compile_blocks"] is False
          and {"compile_blocks", "compile_decoder"} <= shown
          and "compile_mode" not in shown, str(shown))
    seed = tasks["seedvr"]
    editor = seed.create_editor(None)
    editor.set_values(seed.default_values())
    combo = editor.preset_row.combo
    combo.setCurrentIndex(combo.findData("FHD: Quality"))
    editor._apply_preset()
    shown = {name for name, row in editor.rows.items() if not row[1].isHidden()}
    check("seedvr: FHD: Quality: 1080 and no INT8", editor.values["height"] == 1080
          and [editor.values[k] for k in ("model", "vae_dtype", "dit_linear")]
          == ["7b", "fp16-fast", "fp16"] and {"height", "dit_linear"} <= shown
          and "scale" not in shown, str(shown))
    relay = tasks["relayvsr"]
    editor = relay.create_editor(None)
    values = {**relay.default_values(), "codec": "hevc_nvenc", "hevc_nvenc_quality": 21.0}
    editor.set_values(values)
    shown = {name for name, row in editor.rows.items() if not row[1].isHidden()}
    check("relayvsr: only the chosen codec's settings are shown",
          {n for n in shown if "_preset" in n or "_quality" in n or "_format" in n}
          == {"hevc_nvenc_preset", "hevc_nvenc_quality", "hevc_nvenc_format"}, str(shown))
    combo = editor.preset_row.combo
    combo.setCurrentIndex(combo.findData("FHD: Balanced"))
    editor._apply_preset()
    check("relayvsr: choosing a preset keeps the encoding", editor.values
          == {**values, **relay.presets.values("FHD: Balanced"), "preset": "FHD: Balanced"}
          and editor.values["height"] == 1080
          and editor.values["codec"] == "hevc_nvenc" and editor.values["window_size"] == 16
          and editor.values["wan_attention_range"] == "tile")
    hidden = []
    for change in ({}, {"wan_linear": "bf16"}, {"wan_attention": "bf16"}):
        editor.set_values({**preset_values(relay, "4K: Balanced"), **change})
        hidden.append(editor.rows["wan_attention_range"][1].isHidden())
    check("relayvsr: the large model's range is a choice only with both its precisions in int8",
          hidden == [False, True, True], str(hidden))


# -- the real engines' parsers -----------------------------------------------------------------
PARSE = r"""
import json, sys
from pathlib import Path
engine, commands, SIZES = json.load(sys.stdin)
out = []
tried = {}      # an encoder's settings -> its test encode's error ("" = fine)
if engine in ("recavsr", "relayvsr", "seedvr", "swiftvr"):
    if engine == "swiftvr":
        sys.path.insert(0, "scripts")
    import inference
    def test_encode(encoder, args):
        # The engine's own check before the models load: one small frame encoded. Not
        # for NVENC (it needs the GPU).
        if args.video_codec.endswith("_nvenc"):
            return None
        key = json.dumps([str(getattr(args, name, None)) for name in (
            "video_codec", "video_preset", "video_quality", "video_pix_fmt", "video_tune",
            "video_threads", "x265_params", "x264_params", "svtav1_params")])
        if key not in tried:
            try:
                (encoder.for_size(256, 256) if hasattr(encoder, "for_size") else encoder).preflight(24)
                tried[key] = ""
            except Exception as error:
                tried[key] = f"{type(error).__name__}: {error}"[:300]
        return tried[key]
    def parse(argv):
        sys.argv = ["inference.py", *argv]
        args = inference.parse_args()
        # What the encoder makes of it: a wrong combination raises.
        encoder = inference.VideoEncoder.from_args(args)
        encoder.validate(args.output)
        args.video_preset, args.video_quality, args.video_pix_fmt = (
            encoder.resolved_preset, encoder.resolved_quality, encoder.resolved_pixel_format)
        args.max_quality = encoder.spec.max_quality
        args.formats = sorted(encoder.spec.pixel_formats)
        args.presets = sorted(encoder.spec.presets)
        args.tunes = sorted(encoder.spec.tunes)
        args.encoder_options = encoder.options()       # the parameters parsed
        args.preflight = test_encode(encoder, args)
        if engine in ("recavsr", "seedvr"):  # does it take a frame with an odd side?
            try:
                encoder.for_size(541, 961)
                args.odd = True
            except ValueError:
                args.odd = False
            from importlib import import_module
            sizing = import_module(f"{engine}_infer.sizing")
            if args.height is not None:
                from fractions import Fraction
                InputInfo = import_module(f"{engine}_infer.media").InputInfo
                size_for_height = sizing.size_for_height
                args.sizes = [list(size_for_height(InputInfo(h, w, Fraction(24), Fraction(*sar)),
                                                   args.height))[::-1] for w, h, sar in SIZES]
            elif args.scale is not None:
                args.sizes = [list(sizing.scaled_size(h, w, args.scale))[::-1] for w, h, sar in SIZES]
        if engine == "swiftvr" and args.height is not None:
            from fractions import Fraction
            from swiftvr.media import InputInfo, size_for_height
            args.sizes = [list(size_for_height(InputInfo(0, h, w, Fraction(24), Fraction(*sar)),
                                               args.height)) for w, h, sar in SIZES]
        return args
for argv in commands:
    out.append({k: (str(v) if isinstance(v, Path) else v) for k, v in vars(parse(argv)).items()})
print("@@" + json.dumps(out))
"""


# RelayVSR's main() before it loads the models: options that do not go together end it before its
# plan for the GPU memory, and the plan (here for a GPU with 15 GB free and a 16:9 input, as the
# task reckons) ends with the virtual memory it needs. No GPU is visible.
RELAY_MAIN = r"""
import json, sys, types
import psutil, torch
import inference
from refvsr_inference import media
from refvsr_inference.runtime import offload
GIB = 1024 ** 3
class Planned(Exception):
    pass
class Free(float):              # compared with what the run needs: that ends it
    def __lt__(self, needed):
        raise Planned(needed / GIB)
def planned(*args):
    raise Planned(0)
media.input_size = lambda path: (270, 480)
offload.available_commit = lambda: Free(0)
offload.free_gpu_memory = lambda device: 15 * GIB
torch.cuda.mem_get_info = lambda device=None: (15 * GIB, 16 * GIB)
torch.cuda.get_device_capability = lambda device=None: (8, 0)
psutil.virtual_memory = lambda: types.SimpleNamespace(available=64 * GIB)
inference.VideoEncoder.preflight = lambda self, fps: None
def run(argv):
    sys.argv = ["inference.py", *argv]
    try:
        inference.main(inference.parse_args())
    except Planned as end:
        return end.args[0]
    except ValueError as error:
        return str(error)
combinations, commands = json.load(sys.stdin)
needed = [run(argv) for argv in commands]
inference.plan_wan_offload = planned
print("@@" + json.dumps([[run(argv) for argv in combinations], needed]))
"""


# Input sizes and pixel shapes for ReCaVSR's and SwiftVR's --height: DVD, square, anamorphic HD, odd ones.
SIZES = [(720, 480, (8, 9)), (720, 480, (32, 27)), (720, 576, (64, 45)), (1920, 1080, (1, 1)),
         (1440, 1080, (4, 3)), (853, 480, (1, 1)), (64, 44, (1, 1)), (607, 1080, (1, 1))]


def engine_defaults(task) -> dict:
    """The parameters' own defaults: the engine's (a new task's come from its preset)."""
    return {**task.default_values(), **params.defaults(task.parameters)}


def variants(task) -> list[dict]:
    """The defaults, then every other value of each choice and switch (and a number each)."""
    base = engine_defaults(task)
    found = [base]
    for parameter in task.parameters:
        if parameter.name == "audio":
            continue
        if parameter.kind == "choice":
            others = [c.value for c in parameter.choices if c.value != parameter.default]
        elif parameter.kind == "bool":
            others = [not parameter.default]
        elif parameter.kind == "text":
            # One the encoder takes (its test encode would refuse an unknown one).
            others = [{"libx264": "ref=2", "libx265": "rd=3", "libsvtav1": "tile-columns=1"}.get(
                parameter.name.removesuffix("_params"), "-bf 3")]
        elif parameter.kind == "int":
            others = [parameter.default + (4 if parameter.name in ("clip_len", "height") else 1)]
        else:
            others = [parameter.default / 2]
        for value in others:
            values = {**base, parameter.name: value}
            if parameter.name == "compile_mode":
                values["compile_blocks"] = True
            if parameter.name == "height":
                values["size"] = "height"
            if parameter.name == "channels_last":
                values["decoder"] = "wan"
            if "codec" in parameter.enabled_if:
                values["codec"] = parameter.enabled_if["codec"]
            found.append(values)
    if task.id == "recavsr":               # a compile choice left over from bf16
        found += [{**base, "dit_attention": "int8", name: choice, "compile_mode": "reduce-overhead"}
                  for name in ("compile_blocks", "compile_decoder") for choice in (True, False)]
        # INT8 for the decoder, with a compile choice and with the Wan decoder.
        found += [{**base, "decoder_precision": "int8", "compile_decoder": True},
                  {**base, "decoder_precision": "int8", "compile_blocks": True},
                  {**base, "decoder_precision": "int8", "decoder": "wan"},
                  {**base, "lq_proj": "int8", "compile_blocks": True, "compile_decoder": True}]
        # Scales whose sides round (853 x 2.5 = 2132.5, 607 x 1.25 = 758.75).
        found += [{**base, "size": "factor", "scale": scale} for scale in (1.25, 2.5)]
    if task.id == "seedvr":
        found += [{**base, "size": "factor", "scale": scale} for scale in (1.25, 2.5)]
    if task.id == "swiftvr":                # torch.compile left over from bf16; odd heights
        found += [{**base, "dit_linear": "int8", "torch_compile": True},
                  {**base, "size": "height", "height": 1081}]
    if task.id in ("relayvsr", "recavsr", "seedvr", "swiftvr"):
        found += [preset_values(task, name) for name in task.presets.names()]
        found += [{**preset_values(task, name), "codec": "ffv1"} for name in task.presets.names()]
    return found


def encoder_of(values: dict) -> dict:
    """What the engine's encoder should be with these values, and what its codec accepts
    (its test encode passes: "", not tried for NVENC: None)."""
    codec = values["codec"]
    table = encoding.CODECS[codec]
    return {"preflight": None if codec.endswith("_nvenc") else "", "video_codec": codec, "video_preset": values.get(f"{codec}_preset"),
            "video_quality": values.get(f"{codec}_quality"),
            "video_pix_fmt": values[f"{codec}_format"], "max_quality": table.max_quality,
            "formats": sorted(table.formats), "presets": sorted(table.presets),
            "video_tune": values.get(f"{codec}_tune"), "tunes": sorted({*table.tunes, *encoding.NOT_OFFERED_TUNES.get(codec, ())}),
            "video_threads": values.get(f"{codec}_threads")}


def missing_options(values: dict, options: dict) -> list[str]:
    """The task's encoder parameters that are not in the engine's options for the encoder."""
    codec = values["codec"]
    if codec not in encoding.PARAMETERS:
        return []
    nvenc = codec.endswith("_nvenc")
    if not nvenc:
        text = next(v for k, v in options.items() if k.endswith("-params"))
        options = dict(part.split("=", 1) for part in text.split(":"))
        threads = values.get("libx265_threads") if codec == "libx265" else None
        if threads is not None and options.get("pools") != str(threads):
            return [f"pools {options.get('pools')} != {threads}"]
    wanted = {}
    for part in encoding._parts(encoding.encoder_params(values), nvenc):
        name, value = part.split(" " if nvenc else "=", 1)
        wanted[name.lstrip("-").removesuffix(":v")] = value
    return [f"{codec} {k}={v}: {options.get(k)}" for k, v in wanted.items()
            if options.get(k) != v]


def ffmpeg_differences(values: dict, options: dict) -> list[str]:
    """Where ``encoding.ffmpeg_args`` (the FFmpeg task) sets the encoder otherwise than the
    engine does with the same settings. Tuning removed from the parameters stays in the
    engine (built in), so what is missing counts only with the built-in parameters."""
    def flat(options: dict) -> dict:
        found = {}
        for name, value in options.items():
            if name.endswith("-params"):
                found |= {f"{name} {part.split('=', 1)[0]}": part.split("=", 1)[1]
                          for part in value.split(":")}
            else:
                found[name] = str(value)
        return found
    codec = values["codec"]
    args = encoding.ffmpeg_args(values, values[f"{codec}_format"])
    mine = flat({name[1:].removesuffix(":v"): value for name, value in zip(args[::2], args[1::2])})
    for name in ("c", "pix_fmt", "threads", "tag"):     # set apart from the options there
        mine.pop(name, None)
    theirs = flat(options)
    theirs.pop("x265-params log-level", None)
    found = [f"{codec} {k}: ffmpeg {v!r}, engine {theirs.get(k)!r}" for k, v in mine.items()
             if theirs.get(k) != v]
    if values.get(f"{codec}_params", "") == encoding.BY_CODEC[codec].parameters:
        found += [f"{codec} {k}: only the engine" for k in theirs if k not in mine]
    return found


def expected_sizes(type_id: str, values: dict) -> list[list[int]]:
    """What the task works out (to refuse odd sides early), to compare with the engine's."""
    size = sys.modules[type(REGISTRY.get(type_id)).__module__].output_size
    return [list(size(media.VideoFacts(w, h, None, 0.0, 0.0, Fraction(*sar)), values))
            for w, h, sar in SIZES]


def expected(type_id: str, values: dict) -> dict:
    if type_id == "seedvr":
        by_height = values["size"] == "height"
        return {"height": values["height"] if by_height else None,
                "scale": None if by_height else values["scale"],
                **{k: values[k] for k in ("model", "color_fix", "seed", "window", "overlap",
                                          "windows", "vae_dtype", "dit_linear", "vae_tile",
                                          "vae_tile_overlap")},
                "progress_json": True, "fps": None, "frames": None,
                "odd": "444" in values[f"{values['codec']}_format"],
                "sizes": expected_sizes(type_id, values), **encoder_of(values)}
    if type_id == "recavsr":
        by_height = values["size"] == "height"
        int8 = "int8" in (values["dit_linear"], values["dit_attention"])
        decoder = values["decoder_precision"] if values["decoder"] == "flashdecoder" else "bf16"
        result = {"scale": None if by_height else values["scale"],
                  "height": values["height"] if by_height else None,
                  "dit_linear": values["dit_linear"], "dit_attention": values["dit_attention"],
                  "lq_proj": values["lq_proj"], "decoder_precision": decoder,
                  "color_fix": values["color_fix"],
                  "decoder": values["decoder"], "seed": values["seed"],
                  "window": [values["window_h"], values["window_w"]],
                  "compile_blocks": values["compile_blocks"] and not int8,
                  "compile_decoder": values["compile_decoder"]
                  and values["decoder_precision"] == "bf16",
                  "channels_last_decoder": values["decoder"] == "wan" and values["channels_last"],
                  "dit_offload_blocks": "auto", "dit_offload_kv": "auto", "progress_json": True,
                  "odd": "444" in values[f"{values['codec']}_format"], **encoder_of(values)}
        result["compile_mode"] = values["compile_mode"] if result["compile_blocks"] else "default"
        result["sizes"] = expected_sizes(type_id, values)
        return result
    if type_id == "relayvsr":
        return {"height": values["height"] if values["size"] == "height" else None,
                "model_scale": values["model_scale"],
                **{k: values[k] for k in ("window_size", "flash_attention_range", "wan_linear",
                                          "wan_attention", "flash_linear", "flash_attention",
                                          "flash_overlap", "seed", "cpu_threads")},
                "wan_attention_range": "full" if "bf16" in (
                    values["wan_linear"], values["wan_attention"]) else values["wan_attention_range"],
                "dtype": "bf16", "overwrite": True, "progress_json": True,
                "wan_offload_blocks": "auto", "wan_offload_kv": "auto", **encoder_of(values)}
    size = values["size"]
    int8 = values["dit_linear"] == "int8"
    result = {"resolution": f"{values['width']}x{values['height']}" if size == "resolution"
              else None, "height": values["height"] if size == "height" else None,
              "clip_len": values["clip_len"],
              "dit_overlap": values["dit_overlap"], "queue_size": values["queue_size"],
              "attention_backend": values["attention"],
              "torch_compile": values["torch_compile"] and not int8,
              "dit_linear": values["dit_linear"], "decoder_fusion": values["decoder_fusion"],
              "dtype": values["dtype"], "progress_json": True, "vae_budget": 256,
              "dit_token_chunk": None, "dit_offload_blocks": None, **encoder_of(values)}
    if size == "factor":
        result["upscale"] = values["upscale"]
    if size == "height":
        result["sizes"] = expected_sizes(type_id, values)
    return result


# The engines that report progress as JSON: their repository and the files that write it.
PROGRESS_SOURCES = {"recavsr": ("ReCaVSR", "inference.py", "recavsr_infer/progress.py"),
                    "relayvsr": ("RelayVSR", "inference.py", "refvsr_inference/progress.py"),
                    "seedvr": ("SeedVR", "inference.py", "seedvr_infer/progress.py"),
                    "swiftvr": ("SwiftVR", "scripts/inference.py", "swiftvr/progress.py"),
                    "flashvsr": ("FlashVSR_Plus", "inference/run_stream.py")}


def emitted_fields(source: Path) -> tuple[str | None, dict[str, set[str]]]:
    """An engine's progress prefix and the fields it writes per event, from its source: the
    calls ``emit_progress(enabled, "event", field=...)`` / ``_emit(...)``."""
    import ast

    tree = ast.parse(source.read_text(encoding="utf-8"))
    prefix, fields = None, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "PROGRESS_PREFIX"
                                                 for t in node.targets):
            prefix = node.value.value if isinstance(node.value, ast.Constant) else None
        if (isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("emit_progress", "_emit")
                and len(node.args) > 1 and isinstance(node.args[1], ast.Constant)):
            fields.setdefault(node.args[1].value, set()).update(
                k.arg for k in node.keywords if k.arg)
    return prefix, fields


def real_folder(root: Path, type_id: str, repository: str) -> Path:
    """The engine's folder: named after its tool (as in engines/) or its repository."""
    folder = root / type_id
    return folder if folder.is_dir() else root / repository


def progress_checks(root: Path) -> None:
    for type_id, (name, *scripts) in PROGRESS_SOURCES.items():
        sources = [real_folder(root, type_id, name) / script for script in scripts]
        if not all(source.is_file() for source in sources):
            check(f"real {name}: progress source", False, str(sources))
            continue
        prefix, fields = None, {}
        for source in sources:
            found, emitted = emitted_fields(source)
            prefix = prefix or found
            for event, names in emitted.items():
                fields.setdefault(event, set()).update(names)
        missing = [f"{event}: {sorted(wanted - fields.get(event, set()))}"
                   for event, wanted in engine.PROGRESS_FIELDS.items()
                   if wanted - fields.get(event, set())]
        check(f"real {name}: its progress JSON has what the task reads",
              prefix == engine.PROGRESS_PREFIX and not missing,
              f"prefix {prefix!r}; missing " + "; ".join(missing))


def relay_main_checks(task, folder: Path, python: Path, clip: Path) -> None:
    """Of all combinations of RelayVSR's precisions and ranges, the task passes those the engine
    takes as they are, and only those; and the virtual memory it reckons with is what the
    engine's own check asks for."""
    names = ("flash_attention", "wan_linear", "flash_linear", "wan_attention",
             "flash_attention_range", "wan_attention_range")       # (options_of's order)
    every = list(itertools.product(*([c.value for c in task.by_name[name].choices]
                                     for name in names)))
    video = TEMP / "real" / "c.mp4"
    combinations = [["--input", str(clip), "--output", str(video),
                     *(word for name, value in zip(names, values)
                       for word in (f"--{name.replace('_', '-')}", value))] for values in every]
    jobs = {(name, encode): {**preset_values(task, name), **task.encodings.values(encode)}
            for name in task.presets.names()
            for encode in ("H.264 x264", "AV1 NVENC", "AV1 SVT")}
    jobs |= {(name, "INT8, full range"): {**preset_values(task, name), "wan_attention_range": "full"}
             for name in ("FHD: Balanced", "4K: Balanced")}
    commands = [task.command(values, str(clip), video, str(python), folder)[3:]
                for values in jobs.values()]
    env = {**os.environ, "PYTHONPATH": "", "CUDA_VISIBLE_DEVICES": "-1"}
    result = subprocess.run([str(python), "-c", RELAY_MAIN], cwd=folder, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", env=env,
                            input=json.dumps([combinations, commands]), timeout=120)
    marker = [line for line in result.stdout.splitlines() if line.startswith("@@[")]
    if result.returncode != 0 or not marker:
        check("real RelayVSR: its checks before it loads ran", False, result.stderr[-800:])
        return
    ends, needed = json.loads(marker[0][2:])
    refused = {values: end for values, end in zip(every, ends) if end}
    wrong = []
    for values in every:
        full = {**task.default_values(), **dict(zip(names, values)), "preset": ""}
        stopped, passed = task.problems(full), tuple(options_of(task, full)[1:7])
        if not stopped and passed in refused:
            wrong.append(f"{passed}: {refused[passed]}")
        elif values not in refused and (stopped or passed != values):
            wrong.append(f"{values}: the engine takes it; task: {stopped or passed}")
    check(f"real RelayVSR: of {len(every)} combinations of precisions and ranges the task passes "
          "what the engine takes", refused and len(refused) < len(every) and not wrong,
          f"{len(wrong)}: " + "; ".join(wrong[:3]))
    wrong = [f"{' '.join(job)}: {task.memory_needed(values):.1f}, engine "
             f"{own if isinstance(own, str) else round(own, 1)}"
             for (job, values), own in zip(jobs.items(), needed)
             if isinstance(own, str) or not 0 <= task.memory_needed(values) - own < 2]
    check(f"real RelayVSR: the virtual memory of {len(jobs)} tasks: what its own check asks for, "
          "never less", not wrong, f"{len(wrong)}: " + "; ".join(wrong[:4]))


def real_checks(tasks: dict, root: Path, clip: Path) -> None:
    progress_checks(root)
    for type_id, (name, _script) in ENGINES.items():
        folder = real_folder(root, type_id, name)
        python = folder / ".venv" / "Scripts" / "python.exe"
        if not python.is_file():
            check(f"real {name}: venv", False, str(python))
            continue
        task = tasks[type_id]
        all_values = variants(task)
        commands = []
        for number, values in enumerate(all_values):
            suffix = Path(task.video_name(values)).suffix
            video = TEMP / "real" / f"{type_id}-{number}{suffix}"  # must not exist (ReCaVSR)
            commands.append(task.command(values, str(clip), video, str(python), folder)[3:])
        # The engine's defaults: only the input and output.
        commands.append(["--input", str(clip), "--output", str(TEMP / "real" / "d.mp4"),
                         *(["--checkpoint", "c"] if type_id == "swiftvr" else [])])
        env = {**os.environ, "PYTHONPATH": str(folder) if type_id == "swiftvr" else ""}
        result = subprocess.run([str(python), "-c", PARSE], cwd=folder, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", env=env,
                                input=json.dumps([type_id, commands, SIZES]), timeout=300)
        marker = [line for line in result.stdout.splitlines() if line.startswith("@@")]
        if result.returncode != 0 or not marker:
            check(f"real {name}: parser ran", False, result.stderr[-800:])
            continue
        parsed = json.loads(marker[0][2:])
        wrong, other = [], []
        for values, namespace in zip(all_values, parsed):
            for key, want in expected(type_id, values).items():
                if namespace.get(key) != want:
                    wrong.append(f"{key}: {namespace.get(key)!r} != {want!r}")
            if "encoder_options" in namespace:
                wrong += missing_options(values, namespace["encoder_options"])
                other += ffmpeg_differences(values, namespace["encoder_options"])
        check(f"real {name}: {len(all_values)} command lines reach its parser as meant",
              not wrong, "; ".join(wrong[:6]))
        check(f"real {name}: the FFmpeg task sets the encoders as the engine does",
              not other, "; ".join(other[:6]))
        defaults = expected(type_id, engine_defaults(task))
        defaults.pop("overwrite", None)
        defaults.pop("progress_json", None)
        for key in ("odd", *encoder_of(engine_defaults(task))) if "codec" in task.by_name else ():
            defaults.pop(key, None)             # the encoding: the app's presets
        if type_id == "seedvr":                 # its own size: as many pixels as 1280x720
            for key in ("height", "scale", "sizes"):
                defaults.pop(key)
        own = parsed[len(all_values)]
        if type_id == "recavsr":
            own["channels_last_decoder"] = False   # None (auto) = off for FlashDecoder
        differ = [f"{k}: engine {own.get(k)!r}, task {v!r}" for k, v in defaults.items()
                  if own.get(k) != v]
        check(f"real {name}: the task's defaults are the engine's", not differ, "; ".join(differ))
        if type_id == "relayvsr":
            relay_main_checks(task, folder, python, clip)


def main() -> int:
    real = Path(sys.argv[sys.argv.index("--real") + 1]) if "--real" in sys.argv else None
    ffmpeg = tools.resolve("ffmpeg")
    if not ffmpeg or not tools.resolve("ffprobe"):
        print("NG  ffmpeg and ffprobe are needed")
        return 1
    folders = fake_folders()
    set_tools(folders, ffmpeg)
    os.environ["FAKE_FFMPEG"] = ffmpeg
    REGISTRY.load(task_directories())
    tasks = {type_id: REGISTRY.get(type_id) for type_id in ENGINES}
    check("load: recavsr, relayvsr, seedvr, swiftvr", all(tasks.values()), "\n".join(REGISTRY.problems))
    if not all(tasks.values()):
        return 1
    clip = make_clip(ffmpeg)
    part = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
    if part in ("", "values"):
        value_checks(tasks)
    if part in ("", "runs", "runs-engines"):
        run_checks(tasks, folders, clip)
    if part in ("", "runs", "runs-relayvsr"):
        relay_run_checks(tasks["relayvsr"], clip)
    if part in ("", "runs", "runs-sizes"):
        size_run_checks(tasks, folders, clip)
    if part in ("", "editor"):
        editor_checks(tasks)
    if real is not None:
        (TEMP / "real").mkdir(exist_ok=True)
        real_checks(tasks, real, clip)
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
