"""Checks of the AviSynth task and the encode task (ffmpeg), both in
studio/tasks/avisynth: CPU only.

    .venv\\Scripts\\python.exe tools\\check_avisynth.py

Uses a temporary data folder, the ffmpeg found in PATH and AviSynth+ (templates
without plugins). Prints OK / NG per check.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from checklib import check, finish, need_tools, output_as, run_hidden, scratch

TEMP = scratch("studio-check-e-")

from studio.jobs.job import CANCELED, DONE, FAILED, WAITING, Job, TaskEntry  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.taskkit import engine  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

WORK = TEMP / "work"
FFMPEG, FFPROBE = need_tools("ffmpeg", "ffprobe").values()


def streams(path: Path) -> list[str]:
    out = run_hidden([FFPROBE, "-v", "error", "-show_entries", "stream=codec_name",
                      "-of", "json", str(path)])
    return [s["codec_name"] for s in json.loads(out or "{}").get("streams", [])]


def frames(path: Path) -> int:
    out = run_hidden([FFPROBE, "-v", "error", "-count_frames", "-select_streams", "v:0",
                      "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(path)]).strip()
    return int(out or 0)


def pixel_format(path: Path) -> str:
    return run_hidden([FFPROBE, "-v", "error", "-select_streams", "v", "-show_entries",
                       "stream=pix_fmt", "-of", "csv=p=0", str(path)]).strip()


def frame_rate(path: Path) -> tuple[str, ...]:
    out = run_hidden([FFPROBE, "-v", "error", "-select_streams", "v", "-show_entries",
                      "stream=r_frame_rate,avg_frame_rate", "-of", "csv=p=0", str(path)]).strip()
    return tuple(out.split(","))


def run(tasks: list[TaskEntry], inputs: list[Path], name: str,
        event: threading.Event | None = None) -> Job:
    job = output_as(Job(inputs=[str(p) for p in inputs], tasks=tasks), name)
    run_job(job, event or threading.Event(), root=WORK)
    return job


def setup() -> tuple[Path, Path]:
    from studio_tasks.avisynth.core.templates import TemplateStore

    bars = ("# A template without plugins (for the check)\n"
            "BlankClip(length={length}, width={width}, height={height}, pixel_type=\"YV12\", "
            "fps=30, audio_rate=48000, channels=2)\n"
            "Crop(crop_left, crop_top, -crop_right, -crop_bottom)\n"
            "Trim(trim_start, 0)\n")
    store = TemplateStore()
    store.save("Bars", bars.format(length=90, width=320, height=240))
    store.save("Bars6", bars.format(length=180, width=320, height=240))
    store.save("Bars59", bars.format(length=300, width=320, height=240).replace(
        "fps=30", "fps=60000, fps_denominator=1001"))
    store.save("Long", bars.format(length=72000, width=1280, height=720))
    clip = TEMP / "clip {crop@2,2,0,0}.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x240:rate=30:duration=3", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=3", "-c:v", "libx264", "-c:a", "aac", "-shortest",
                    str(clip)], check=True, stdin=subprocess.DEVNULL)
    second = TEMP / "second.mp4"
    shutil.copy(clip, second)
    return clip, second


def chapter_count(path: Path) -> int:
    out = run_hidden([FFPROBE, "-v", "error", "-show_chapters", "-of", "json", str(path)])
    return len(json.loads(out or "{}").get("chapters", []))


def main() -> int:
    REGISTRY.load(task_directories())
    task = REGISTRY.get("avisynth")
    encode = REGISTRY.get("ffmpeg")
    check("load: avisynth and ffmpeg (one folder)", task is not None and encode is not None
          and encode.folder == task.folder, "\n".join(REGISTRY.problems))
    if task is None or encode is None:
        return 1
    empty_checks(task)
    clip, second = setup()
    store_checks()
    avs_checks(task, clip)
    encode_checks(encode)
    run_checks(task, encode, clip, second)
    editor_checks(task, clip)
    template_row_checks(task, clip)
    template_page_checks()
    variable_checks(task, clip)
    encode_editor_checks(encode)
    return finish(TEMP)


def empty_checks(task) -> None:
    """A new installation: no templates (none is built in)."""
    from studio_tasks.avisynth.core.templates import TemplateStore

    values = task.default_values()
    check("no templates: none built in, a new task has none",
          TemplateStore.current().names() == [] and values["template"] == "", str(values))
    check("no templates: the task says there is no script", task.problems(values) != []
          and task.problems({**values, "script": "  "}) != [])
    own = {**values, "script": "# @input: d2v\nVersion()"}
    check("no templates: a script written in the job is enough", task.problems(own) == []
          and task.summary(own) == task.tr("own script"), task.summary(own))
    check("no templates: the own script's directives count",
          task.input_problems(own, None, ["a.mp4"]) != [])
    check("no templates: no file is made for reading them", not TemplateStore.default_path().exists())


def store_checks() -> None:
    from studio.data_files import LOAD_PROBLEMS
    from studio_tasks.avisynth.core.errors import JobError
    from studio_tasks.avisynth.core.templates import TemplateStore

    path = TEMP / "store" / "templates.json"
    store = TemplateStore(path)
    store.save("B", "b\r\n")
    store.save("a / 1", "one")
    check("templates: kept in one file, any name, \\n line ends",
          TemplateStore(path).names() == ["a / 1", "B"] and TemplateStore(path).text("B") == "b\n"
          and [p.name for p in path.parent.iterdir()] == ["templates.json"])
    store.rename("B", "C")
    store.rename("C", "D")
    store = TemplateStore(path)
    check("templates: a renamed one is found by its former names",
          store.names() == ["a / 1", "D"] and store.find("B") == "D" and store.find("C") == "D"
          and store.text("B") == "b\n")
    store.save("B", "new")
    check("templates: a former name taken by another one is that one's",
          TemplateStore(path).text("B") == "new" and TemplateStore(path).find("C") == "D")
    store.delete("B")
    check("templates: a deleted one's name finds nothing", TemplateStore(path).find("B") is None
          and TemplateStore(path).find("") is None)
    refused = 0
    for action in (lambda: store.rename("D", "a / 1"), lambda: store.save("  ", "x")):
        try:
            action()
        except JobError:
            refused += 1
    check("templates: a taken or empty name is refused", refused == 2
          and TemplateStore(path).names() == ["a / 1", "D"])
    LOAD_PROBLEMS.clear()
    path.write_text('{"version": 1, "templates": [{"name": "x"}]}', "utf-8")
    check("templates: a file it cannot use is set aside and reported",
          TemplateStore(path).names() == [] and len(LOAD_PROBLEMS) == 1 and not path.exists()
          and len(list(path.parent.glob("templates.incompatible-*.json"))) == 1, str(LOAD_PROBLEMS))
    LOAD_PROBLEMS.clear()


def avs_checks(task, clip: Path) -> None:
    from studio_tasks.avisynth.core.templates import TemplateStore

    values = task.default_values()
    check("avisynth defaults: a template, no presets",
          values["template"] == "Bars" and "video_preset" not in values, str(values))
    tagged = task.new_job_values(values, [str(clip)])
    check("new job: the crop tag of the file name", tagged["crop_offset"] == [2, 2, 0, 0],
          str(tagged["crop_offset"]))
    check("avisynth: the output is a script", task.output_extension(values, ".mp4") == ".avs")
    check("avisynth: makes an intermediate file", task.intermediate)
    check("avisynth summary", task.summary({**values, "template": "Bars"}) == "Bars")
    check("avisynth summary: * for an edited script",
          task.summary({**values, "template": "Bars", "script": "x"}) == "Bars*")
    check("problems: a missing template", task.problems({**values, "template": "Nope"}) != [])
    check("saved: an old key (video_preset)", task.saved_problems({**values, "video_preset": "FFV1"})
          != [])
    check("saved: a wrong crop", task.saved_problems({"crop_offset": [1, 2]}) != [])
    check("saved: today's values", task.saved_problems(values) == [])
    bars = {**values, "template": "Bars"}
    before = task.fingerprint(bars)
    store = TemplateStore()
    text = store.text("Bars")
    store.save("Bars", text + "# changed\n")
    check("fingerprint: changes with the template", task.fingerprint(bars) != before)
    store.save("Bars", text)
    store.rename("Bars", "Test bars")
    check("a renamed template: jobs that name it run as before",
          task.fingerprint(bars) == before and task.problems(bars) == []
          and task.summary(bars) == "Test bars", task.summary(bars))
    store.rename("Test bars", "Bars")


# What the video's settings were until 2026-12-23: ffmpeg's options as text.
OLD_FFV1 = "-c:v ffv1 -level 3 -coder 1 -context 1 -g 1 -slices 24 -slicecrc 1 -threads 0"


def encode_checks(encode) -> None:
    from studio_tasks.avisynth.core.encoder import ScriptInfo
    from studio_tasks.avisynth.core.errors import JobError
    from studio_tasks.avisynth.encode import AUDIO_TYPES, audio_values, video_options

    values = encode.default_values()
    check("encode defaults: FFV1 in the input's pixel format + Opus", values["codec"] == "ffv1"
          and values["encode_preset"] == "FFV1" and values["ffv1_as_input"]
          and not values["libx264_as_input"]
          and values["audio_preset"] == "Opus (loudness -23 LUFS)", str(values))
    check("encode: the extension is the container's", [
        encode.output_extension({**values, **changes}, ".avs") for changes in (
            {}, {"container": ".mkv"}, {"codec": "libx264"}, {"codec": "copy"},
            {"codec": "copy", "container": ".mp4"}, {"codec": "custom", "custom_ext": ".mov"})]
        == [".mp4", ".mkv", ".mp4", ".mkv", ".mp4", ".mov"])
    check("encode summary", encode.summary(values) == "FFV1 · Opus (loudness -23 LUFS)",
          encode.summary(values))
    check("encode summary: * for a changed setting", all(
        encode.summary({**values, **changes}).startswith("FFV1* · ") for changes in (
            {"ffv1_threads": 4}, {"container": ".mkv"}, {"ffv1_as_input": False})))
    check("encode summary: this task's own codecs", [
        encode.summary({**values, "codec": codec}).split(" · ")[0] for codec in ("copy", "custom")]
        == [encode.tr("copy"), encode.tr("own options")])
    silent = values | audio_values(None, keep=values)
    check("encode summary: no audio", encode.summary(silent).endswith(encode.tr("no audio")),
          encode.summary(silent))
    check("encode problems: none for the defaults", encode.problems(values) == [])
    check("encode problems: copied audio cannot be normalized",
          encode.problems({**values, "audio_args": "-c:a copy"}) != [])
    custom = {**values, "codec": "custom", "custom_args": "-c:v prores_ks", "custom_ext": "mov"}
    check("encode problems: own options need the options and a file type",
          encode.problems(custom) == [] and encode.problems({**custom, "custom_ext": "."}) != []
          and encode.problems({**custom, "custom_args": " "}) != [])
    check("encode saved: today's values", encode.saved_problems(values) == [])
    check("encode saved: a missing key", encode.saved_problems(
        {k: v for k, v in values.items() if k != "lufs"}) != [])
    check("encode saved: an unknown key", encode.saved_problems({**values, "x": 1}) != [])

    # The options.
    even, odd = ScriptInfo(width=320, height=240), ScriptInfo(width=321, height=240)
    options = " ".join(video_options(values, even)).replace(":v ", " ")
    check("encode options: FFV1's are what they were", options.replace("-c ", "-c:v ") == OLD_FFV1,
          options)
    check("encode options: another pixel format when asked for",
          video_options({**values, "ffv1_as_input": False}, even)[-2:]
          == ["-pix_fmt:v", "yuv420p10le"])
    x264 = {**values, **encode.video_values("H.264 x264")}
    check("encode options: x264", video_options(x264, even) == [
        "-c:v", "libx264", "-preset:v", "slow", "-crf:v", "16", "-tune:v", "film",
        "-threads:v", "32", "-x264-params:v", "aq-mode=3:bframes=8", "-pix_fmt:v", "yuv420p"],
        str(video_options(x264, even)))
    check("encode options: 4:4:4 for an odd side", video_options(x264, odd)[-1] == "yuv444p")
    hevc = video_options({**values, **encode.video_values("HEVC NVENC")}, even)
    check("encode options: HEVC NVENC, all for the video, the tag Apple players need",
          hevc[:8] == ["-c:v", "hevc_nvenc", "-preset:v", "p7", "-cq:v", "16", "-tune:v", "uhq"]
          and hevc[-4:] == ["-pix_fmt:v", "p010le", "-tag:v", "hvc1"]
          and all(name.endswith(":v") for name in hevc[::2]), str(hevc))
    svt = video_options({**values, **encode.video_values("AV1 SVT"), "libsvtav1_tune": "ssim"}, even)
    check("encode options: SVT-AV1's tune is among its parameters",
          svt[svt.index("-svtav1-params:v") + 1] == "tune=2:enable-variance-boost=1:lp=5", str(svt))
    check("encode options: one's own, with the input's size", video_options(
        {**custom, "custom_args": "-c:v prores_ks -vf scale={width*2}:-2"}, even)
        == ["-c:v", "prores_ks", "-vf", "scale=640:-2"])
    try:
        video_options({**values, "codec": "hevc_nvenc", "hevc_nvenc_params": "-bf 4 stray"}, even)
        refused = False
    except JobError:
        refused = True
    check("encode options: NVENC parameters that are not pairs are refused", refused)

    # What the saved outputs depend on.
    same = encode.fingerprint(values)
    check("encode fingerprint: the names and the other codecs do not count", all(
        encode.fingerprint({**values, **changes}) == same for changes in (
            {"encode_preset": "x"}, {"audio_preset": "x"}, {"libx264_quality": 30.0},
            {"ffv1_format": "yuv444p"}, {"custom_args": "x"})))
    check("encode fingerprint: the chosen ones do", len({encode.fingerprint({**values, **changes})
        for changes in ({}, {"ffv1_threads": 4}, {"ffv1_as_input": False}, {"container": ".mp4"},
                        {"codec": "copy"}, {"lufs": -20.0}, {"audio_preset": ""})}) == 7)

    # Values saved before the shared presets.
    audio = {k: v for k, v in values.items() if k in AUDIO_TYPES}
    def upgraded(args: str, ext: str = "mkv", **more) -> dict:
        return encode.upgrade_values({"video_preset": "Any", "video_args": args, "ext": ext,
                                      "bit_depth": 0, **more, **audio})
    check("saved before: FFV1 is today's", upgraded(OLD_FFV1) == encode.full_values(values)
          and encode.upgrade_values(values) == values, str(upgraded(OLD_FFV1)))
    check("saved before: FFV1 into .mp4", upgraded(OLD_FFV1, "mp4")
          == encode.full_values({**values, "container": ".mp4"}))
    old = upgraded("-c:v copy")
    check("saved before: FFV1 with the file type of then: the automatic one",
          encode.output_extension(upgraded(OLD_FFV1), "") == ".mp4")
    check("saved before: a copy", (old["codec"], encode.output_extension(old, "")) == ("copy", ".mkv"))
    old = upgraded("-c:v libx264 -crf 18", "mov")
    check("saved before: other options are one's own", old["codec"] == "custom"
          and video_options(old, even) == ["-c:v", "libx264", "-crf", "18"]
          and encode.output_extension(old, "") == ".mov" and encode.saved_problems(old) == [])
    check("saved before: with a bit depth: not read",
          encode.saved_problems(upgraded(OLD_FFV1, bit_depth=10)) != [])


def run_checks(task, encode, clip: Path, second: Path) -> None:
    script = {**task.default_values(), "template": "Bars", "trim_start": 30,
              "crop_offset": [0, 0, 0, 0]}
    coded = encode.default_values()
    job = run([TaskEntry("avisynth", script), TaskEntry("ffmpeg", coded)], [clip], "bars")
    out = Path(job.result_path or "")
    check("script + encode: done", job.status == DONE, job.error)
    check("script + encode: FFV1 + Opus from the script", streams(out) == ["ffv1", "opus"],
          str(streams(out)))
    check("script + encode: trim_start reaches the script", frames(out) == 60, str(frames(out)))
    check("script + encode: the loudness pass is logged",
          any("Analyzing audio" in line for line in job.log))
    check("script + encode: progress", job.tasks[1].frames_total == 60
          and job.tasks[1].frames_done == 60,
          f"{job.tasks[1].frames_done}/{job.tasks[1].frames_total}")
    check("work folder removed after success", not (WORK / job.id).exists())

    job = run([TaskEntry("avisynth", script)], [clip], "alone")
    check("a job cannot end with the script", job.status == FAILED
          and "only the task after it can use" in job.error, job.error)

    check("encode: FFV1 keeps the script's pixel format", pixel_format(out) == "yuv420p",
          pixel_format(out))

    direct = {**coded, "audio_args": "-c:a copy", "audio_preset": "Copy", "normalize": "none"}
    job = run([TaskEntry("ffmpeg", direct)], [clip], "direct")
    out = Path(job.result_path or "")
    check("encode alone: a video file", job.status == DONE and streams(out) == ["ffv1", "aac"],
          f"{job.error} {streams(out)}")

    # The other codecs (NVENC: only the options, above), what they should write, side by side.
    cases = {
        "FFV1": ({"ffv1_as_input": False}, ".mp4", "ffv1", "yuv420p10le"),
        "FFV1 into .mkv": ({"container": ".mkv"}, ".mkv", "ffv1", "yuv420p"),
        "H.264 x264": (encode.video_values("H.264 x264"), ".mp4", "h264", "yuv420p"),
        "HEVC x265": (encode.video_values("HEVC x265"), ".mp4", "hevc", "yuv420p10le"),
        "AV1 SVT": (encode.video_values("AV1 SVT"), ".mp4", "av1", "yuv420p10le"),
        "a copy": ({"codec": "copy"}, ".mkv", "h264", "yuv420p"),
        "own options": ({"codec": "custom", "custom_args": "-c:v prores_ks -profile:v 3",
                         "custom_ext": "mov"}, ".mov", "prores", "yuv422p10le")}
    with ThreadPoolExecutor(3) as pool:
        jobs = list(pool.map(lambda item: run(
            [TaskEntry("ffmpeg", {**direct, **item[1][0]})], [clip], "coded " + item[0]),
            cases.items()))
    for (name, (_, suffix, codec, pixels)), job in zip(cases.items(), jobs):
        out = Path(job.result_path or "")
        got = (out.suffix, streams(out), pixel_format(out), frames(out)) \
            if job.status == DONE else job.error
        check(f"encode: {name}", got == (suffix, [codec, "aac"], pixels, 90), str(got))

    # .mkv has times in 1/1000 s: 19001/317 for this one.
    job = run([TaskEntry("avisynth", {**script, "template": "Bars59"}), TaskEntry("ffmpeg", coded)],
              [clip], "rate")
    out = Path(job.result_path or "")
    check("encode: FFV1 keeps 59.94 fps exact", job.status == DONE and frame_rate(out)
          == ("60000/1001", "60000/1001"), f"{job.error} {out.suffix} {frame_rate(out)}")

    # What the output's file type cannot hold: said before the encode.
    hard = TEMP / "truehd.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(clip), "-c:v", "copy", "-c:a", "truehd",
                    "-strict", "-2", str(hard)], check=True, stdin=subprocess.DEVNULL)
    job = run([TaskEntry("ffmpeg", direct)], [hard], "hard")
    check("encode: audio .mp4 cannot hold: refused with what to do", job.status == FAILED
          and "truehd" in job.error and ".mp4" in job.error
          and not any("Encode: " in line for line in job.log), job.error)
    job = run([TaskEntry("ffmpeg", {**direct, "container": ".mkv"})], [hard], "hard mkv")
    check("encode: .mkv holds it", job.status == DONE
          and streams(Path(job.result_path or "")) == ["ffv1", "truehd"], job.error)
    real = engine.container_problem
    engine.container_problem = lambda _f, _c, trial, ffv1, _a: ("video", "no tag") \
        if ffv1 and trial.suffix == ".mp4" else ("", "")
    job = run([TaskEntry("ffmpeg", direct)], [clip], "old ffmpeg")
    other = run([TaskEntry("ffmpeg", {**direct, "container": ".mkv"})], [clip], "old ffmpeg mkv")
    engine.container_problem = real
    check("encode: an ffmpeg that cannot write ffv1 into .mp4: said so, .mkv works",
          job.status == FAILED and "8.0" in job.error and ".mkv" in job.error
          and other.status == DONE, f"{job.error} {other.error}")

    copy = {**coded, "codec": "copy"}
    job = run([TaskEntry("avisynth", script), TaskEntry("ffmpeg", copy)], [clip], "copy")
    check("encode: a script's video cannot be copied", job.status == FAILED
          and "copy of the video stream" in job.error, job.error)

    six = {**script, "template": "Bars6", "trim_start": 0, "file_chapters": True}
    job = run([TaskEntry("avisynth", six), TaskEntry("ffmpeg", coded)], [clip, second], "chapters")
    out = Path(job.result_path or "")
    check("two inputs: a chapter at each file's start", job.status == DONE
          and chapter_count(out) == 2, f"{job.error} {chapter_count(out)}")

    # The reason of a failure: its first error, not one ffmpeg went on after.
    from studio_tasks.avisynth.core.proc import FfmpegErrors

    lines = FfmpegErrors()
    plain = lines.read("[info] Stream mapping:")
    lines.read("[mpeg2video @ 000001f2] [error] ac-tex damaged at 3 4")
    lines.went_on()
    lines.read("[out#0/mp4 @ 0000abc0] [error] Error writing trailer: No space left on device")
    lines.read("[error] Conversion failed!")
    check("reason: not an error it went on after", plain == "Stream mapping:" and lines.reason()
          == "Error writing trailer: No space left on device", lines.reason())
    lines = FfmpegErrors()
    lines.read("something else")
    check("reason: without an error line, its last one", lines.reason() == "something else")

    # A script with an error: what it is, after the file's name.
    wrong = {**script, "script": "NoSuchFilter()\n"}
    job = run([TaskEntry("avisynth", wrong), TaskEntry("ffmpeg", coded)], [clip], "wrong")
    first, _, rest = job.error.partition("\n")
    check("script error: the reason follows the script's name", job.status == FAILED
          and first.startswith("ffprobe cannot read ") and "\\" not in first
          and rest.startswith("Script error: ") and "NoSuchFilter" in rest, job.error)

    # A failed encode keeps the script; the next run reuses it.
    broken = {**coded, "codec": "custom", "custom_args": "-c:v no-such-encoder"}
    job = output_as(Job(inputs=[str(clip)], tasks=[TaskEntry("avisynth", script),
                                         TaskEntry("ffmpeg", broken)]), "again")
    run_job(job, threading.Event(), root=WORK)
    check("bad encoder: failed, the script kept", job.status == FAILED
          and Path(job.tasks[0].output).is_file(), job.error)
    check("bad encoder: with ffmpeg's reason", "no-such-encoder" in job.error
          and "\n" not in job.error, job.error)
    job.tasks[1].values = {**coded, "codec": "custom",
                           "custom_args": "-c:v libx264 -preset no-such-preset"}
    job.status = WAITING
    run_job(job, threading.Event(), root=WORK)
    check("bad option: the first error of the encoder is the reason, without its address",
          job.status == FAILED and "no-such-preset" in job.error and " @ 0" not in job.error,
          job.error)
    check("bad option: the log has its lines without the level of plain ones",
          any("[error] " in line for line in job.log)
          and not any("[info] " in line for line in job.log), str(job.log[-6:]))
    job.tasks[1].values = coded
    job.status = WAITING
    run_job(job, threading.Event(), root=WORK)
    check("rerun: the script reused", job.status == DONE
          and any(line.startswith("Reusing ") for line in job.log), job.error)

    event = threading.Event()
    holder: list[Job] = []
    long = {**script, "template": "Long", "trim_start": 0}
    thread = threading.Thread(target=lambda: holder.append(run(
        [TaskEntry("avisynth", long), TaskEntry("ffmpeg", coded)], [clip], "cancel", event)))
    thread.start()
    time.sleep(6)
    begin = time.monotonic()
    event.set()
    thread.join(60)
    took = time.monotonic() - begin
    job = holder[0] if holder else None
    check(f"cancel: canceled in {took:.1f}s", job is not None and job.status == CANCELED
          and took < 5, f"{job and job.status} {job and job.error}")
    check("cancel: no partial output left",
          not list(TEMP.glob("cancel*")) and not list(TEMP.glob(".cancel*")),
          str(list(TEMP.glob("*cancel*"))))


def editor_checks(task, clip: Path) -> None:
    from PySide6.QtWidgets import QApplication

    if QApplication.instance() is None:
        QApplication([])
    editor = task.create_editor(None)
    seen: list[dict] = []
    editor.edited.connect(seen.append)
    editor.set_job("job1", [str(clip)])
    editor.set_values({**task.default_values(), "template": "Bars"})
    check("editor: set_values sends nothing", seen == [])
    from studio.widgets import Section
    check("editor: no Input list (the app shows the inputs)",
          not hasattr(editor.panel, "inputs")
          and "Input" not in [w.accessibleName() for w in editor.panel.findChildren(Section)])
    check("editor: no profile, presets or output (the app's)", not any(
        hasattr(editor.panel, name) for name in ("video", "audio", "profile", "out_dir",
                                                  "out_name", "out_path", "heading")))
    check("editor: preview allowed with an input", editor.panel.preview_button.isEnabled())
    editor.panel.trim.setValue(12)
    check("editor: an edit sends the values", seen and seen[-1]["trim_start"] == 12
          and seen[-1]["template"] == "Bars" and "video_preset" not in seen[-1], str(seen[-1:]))
    editor.panel.params.setPlainText("strength=2")
    check("editor: parameters", seen[-1]["params"] == "strength=2")
    editor.set_read_only(True)
    before = len(seen)
    editor.panel.trim.setValue(20)
    check("editor: read-only sends nothing", len(seen) == before)
    editor.set_read_only(False)
    editor.set_job("job1", [])
    editor.set_values({**task.default_values(), "template": "Bars"})
    check("editor: no preview without the input", not editor.panel.preview_button.isEnabled())
    # The crop's results are in the text color (rich text without one of its own).
    from PySide6.QtWidgets import QLabel

    from studio.shell import theme

    before = theme.current()
    theme.apply(theme.BUILT_IN["Dark"])
    editor.panel.crop.set_values([8, 8, 0, 0], [0, 0, 0, 0])
    label = QLabel(editor.panel.crop.results[0].text())     # (alone: with its background)
    picture = label.grab().toImage()
    lights = [picture.pixelColor(x, y).lightness() for x in range(picture.width())
              for y in range(picture.height())]
    check("editor: the crop's results show no black on dark colors",
          max(lights) > 180 and min(lights) >= theme.color("window").lightness(),
          f"{min(lights)}-{max(lights)}")
    theme.apply(before)
    check("editor: the preview's work folder is the task's",
          editor.job.id.replace("\\", "/") in ("job1/avisynth",), editor.job.id)


def template_row_checks(task, clip: Path) -> None:
    """The template's row in the task's settings: as a preset's (choose, save, delete,
    Organize), and what a job keeps."""
    from PySide6.QtWidgets import QMessageBox

    from studio import grouped_choice
    from studio_tasks.avisynth.core.templates import TemplateStore
    from studio_tasks.avisynth.gui import template_list

    asked: list[str] = []
    answers = {"yes": True}
    QMessageBox.question = staticmethod(lambda *a, **k: (
        asked.append(a[2]), QMessageBox.StandardButton.Yes if answers["yes"]
        else QMessageBox.StandardButton.No)[1])
    named: list[tuple] = []

    def name_it(answer):
        def ask(parent, title, label, items, current, organizer=None, refresh=None):
            named.append((current, organizer is not None, refresh is not None))
            return answer
        grouped_choice.ask_name = ask

    editor = task.create_editor(None)
    seen: list[dict] = []
    editor.edited.connect(seen.append)
    editor.set_job("job1", [str(clip)])
    editor.set_values({**task.default_values(), "template": "Bars", "script": ""})
    panel = editor.panel
    row = panel.template_row
    check("row: the job's template, to save and delete", panel.template.currentData() == "Bars"
          and row.save_button.isEnabled() and row.delete_button.isEnabled())
    check("row: Organize renames and deletes", panel.template.organizer.rename is not None
          and panel.template.organizer.delete is not None)

    template_list.template_arrangement().save([("Tests", ["Bars"]), ("", ["Bars6", "Long"])])
    text = TemplateStore.current().text("Bars")
    panel.script.setPlainText(text + "# mine\n")
    check("row: an edited script is the job's own", seen[-1]["script"].endswith("# mine\n")
          and TemplateStore.current().text("Bars") == text and panel.reset_script.isEnabled())
    name_it("Mine")
    row.save.emit()
    check("row: saved as a new template, used by the job", seen[-1]["template"] == "Mine"
          and seen[-1]["script"] == "" and TemplateStore.current().text("Mine") == text + "# mine\n"
          and panel.template.currentData() == "Mine", str(seen[-1]))
    check("row: the name's list offers the job's template, with Organize",
          named == [("Bars", True, True)], str(named))
    check("row: a new template joins the category of the one it was made from",
          template_list.template_arrangement().groups(TemplateStore.current().names())[0]
          == ("Tests", ["Bars", "Mine"]))
    panel.script.setPlainText("Version()\n")
    asked.clear()
    answers["yes"] = False
    name_it("Mine")
    row.save.emit()
    check("row: replacing one is asked first (No: nothing changes)", len(asked) == 1
          and TemplateStore.current().text("Mine") == text + "# mine\n"
          and editor.job.script == "Version()\n", str(asked))
    answers["yes"] = True
    row.save.emit()
    check("row: replaced", TemplateStore.current().text("Mine") == "Version()\n"
          and seen[-1]["script"] == "")

    panel.template.organizer.rename("Mine", "Renamed")
    panel.template.organized.emit()
    check("row: a renamed template stays the job's", panel.template.currentData() == "Renamed"
          and editor.job.template == "Mine" and editor.job.script == ""
          and panel.script.toPlainText() == "Version()\n")
    row.delete.emit()
    check("row: deleted, the job keeps the script as its own",
          TemplateStore.current().find("Mine") is None and seen[-1]["script"] == "Version()\n"
          and task.problems(seen[-1]) == [] and not row.delete_button.isEnabled()
          and not panel.reset_script.isEnabled(), str(seen[-1]))
    index = panel.template.findData("Mine")
    panel.template.setCurrentIndex(index)
    panel.template.activated.emit(index)
    check("row: choosing the missing one changes nothing", index >= 0
          and editor.job.script == "Version()\n" and editor.job.template == "Mine")
    editor.set_read_only(True)
    check("row: read-only", not panel.template.isEnabled() and not row.save_button.isEnabled()
          and not row.delete_button.isEnabled())
    editor.set_read_only(False)

    editor.set_values({**task.default_values(), "template": "", "script": ""})
    check("row: no template, an empty script to write in", panel.template.currentIndex() == -1
          and panel.script.toPlainText() == "" and not panel.script.isReadOnly()
          and panel.script_error.isHidden() and not row.save_button.isEnabled())
    check("row: the empty script's hint is not under the current line's color",
          panel.script.placeholderText() != "" and panel.script.extraSelections() == [])
    panel.script.setPlainText("Version()")
    check("row: a script written without a template", seen[-1]["script"] == "Version()"
          and task.problems(seen[-1]) == [] and row.save_button.isEnabled())


def template_page_checks() -> None:
    """Preferences > AviSynth > Templates."""
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from studio import grouped_choice
    from studio_tasks.avisynth.core.templates import TemplateStore
    from studio_tasks.avisynth.gui import template_editor, template_list

    page = template_editor.TemplatePage("Bars6")
    rows = [page.list.item(i).text() for i in range(page.list.count())]
    check("page: the templates under their categories",
          rows == ["Tests", "Bars", "Uncategorized", "Bars6", "Long", "Bars59"], str(rows))
    check("page: opened at the one asked for", page.current == "Bars6"
          and page.editor.toPlainText() == TemplateStore.current().text("Bars6"))
    page.editor.setPlainText("Changed()\n")
    page.editor.document().setModified(True)
    check("page: Save writes it", page.save_button.isEnabled() and page._save()
          and TemplateStore.current().text("Bars6") == "Changed()\n"
          and not page.save_button.isEnabled())
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    warned: list[str] = []
    QMessageBox.warning = staticmethod(lambda *a, **k: warned.append(a[2]))
    QInputDialog.getText = staticmethod(lambda *a, **k: ("Copy", True))
    page.select("Bars")
    page._duplicate()
    groups = template_list.template_arrangement().groups
    check("page: a copy, next to the original", page.current == "Copy"
          and TemplateStore.current().text("Copy") == TemplateStore.current().text("Bars")
          and groups(TemplateStore.current().names())[0] == ("Tests", ["Bars", "Copy"]))
    page._new()
    check("page: a name that is taken is refused", len(warned) == 1 and page.current == "Copy")
    QInputDialog.getText = staticmethod(lambda *a, **k: ("Copy 2", True))
    page._rename()
    check("page: renamed, in its place", page.current == "Copy 2"
          and TemplateStore.current().find("Copy") == "Copy 2"
          and groups(TemplateStore.current().names())[0] == ("Tests", ["Bars", "Copy 2"]))
    page._delete()
    check("page: deleted, another one shown", "Copy 2" not in TemplateStore.current().names()
          and page.current == "Bars", str(page.current))
    organized: list = []

    class Dialog:
        def __init__(self, _parent, organizer):
            organized.append(organizer)

        def exec(self):
            organized[-1].rename("Bars", "Bars 1")

    template_editor.ArrangeDialog, real = Dialog, template_editor.ArrangeDialog
    page._organize()
    template_editor.ArrangeDialog = real
    check("page: Organize, the renamed one still shown", page.current == "Bars 1"
          and real is grouped_choice.ArrangeDialog, str(page.current))
    for _ in range(len(TemplateStore.current().names())):
        page._delete()
    check("page: none left: nothing to edit or save", page.current is None
          and page.list.count() == 0 and not page.editor.isEnabled()
          and not page.save_button.isEnabled() and page.status.text() != "")
    page._new()
    check("page: a new one to start from", page.current == "Copy 2"
          and page.editor.toPlainText() == template_editor.NEW_TEXT)


def variable_checks(task, clip: Path) -> None:
    """The variables a script gets, the working folder for index files, the editors' list of
    them and the functions they suggest."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from studio.jobs.checks import saving_problems
    from studio.jobs.plan import work_dir
    from studio.jobs.saving import Saving
    from studio_tasks.avisynth.core import avs, avsfuncs, completion, encoder
    from studio_tasks.avisynth.core.job import Job as AvsJob
    from studio_tasks.avisynth.gui.code_editor import CodeEditor
    from studio_tasks.avisynth.gui.variable_menu import variable_button

    given = encoder.script_variables(
        AvsJob(inputs=[str(clip), str(clip)]), avs.Template("", ""),
        {"d2v_path": Path("a.d2v"), "wav_path": "", "wav_path_1": "", "wav_count": 1}, TEMP)
    check("variables: the list has every one a script gets, and no other",
          set(given) - {"input_path_2"} == set(completion.VARIABLES),
          str(set(given) ^ set(completion.VARIABLES)))
    check("variables: found in a script, not in its comments or as part of a name",
          avs.uses_variable('x = WORK_DIR + "\\a"', "work_dir")
          and avs.uses_variable('F("#", work_dir)', "work_dir")
          and not avs.uses_variable("F() # work_dir\nmy_work_dir = 1", "work_dir"))

    functions = {f.name.lower(): f for f in avsfuncs.load([])}
    check("completion: AviSynth's own functions, listed by a process of its own",
          {"trim", "crop", "blankclip"} <= set(functions), str(len(functions)))

    # A file a script writes in the working folder: there after a failure, gone when done.
    script = ('BlankClip(length=10, width=64, height=64, pixel_type="YV12", fps=30)\n'
              'WriteFileStart(work_dir + "\\seen.txt", "work_dir")\n')
    if "lwlibavvideosource" in functions:
        script = ("v = LWLibavVideoSource(input_path, cachedir=work_dir)\n"
                  "a = LWLibavAudioSource(input_path, cachedir=work_dir)\n"
                  'WriteFileStart(v, work_dir + "\\seen.txt", "work_dir")\nAudioDub(v, a)\n')
    else:
        print("--  variables: no L-SMASH Works here, its index files are not checked")
    values = {**task.default_values(), "template": "", "script": script}
    encode = REGISTRY.get("ffmpeg")
    broken = {**encode.default_values(), "codec": "custom", "custom_args": "-c:v no_such_encoder",
              "custom_ext": ".mkv"}
    job = run([TaskEntry("avisynth", values), TaskEntry("ffmpeg", broken)], [clip], "Index")
    folder = work_dir(job, WORK) / "avisynth"
    seen = folder / "seen.txt"
    check("work_dir: the job's working folder", job.status == FAILED and seen.is_file()
          and seen.read_text("mbcs").strip().lower() == str(folder).lower(),
          f"{job.status} {job.error} {seen.is_file()}")
    if "lwlibavvideosource" in functions:
        check("work_dir: one index file, for the video and the audio, and none by the input",
              len(list(folder.glob("*.lwi"))) == 1 and not list(clip.parent.glob("*.lwi")),
              str([p.name for p in folder.iterdir()]))
    job.tasks[1].values = encode.default_values()
    run_job(job, threading.Event(), root=WORK)
    check("work_dir: removed when the job is done", job.status == DONE and not folder.exists(),
          job.error)

    job.tasks[0].saving = Saving(place="input", name="{name}_script").to_dict()
    problems = saving_problems(job)
    check("work_dir: such a script is not saved (its folder goes with the job)",
          len(problems) == 1 and "working folder" in problems[0], str(problems))
    job.tasks[0].values = {**values, "script": "Version() # work_dir\n"}
    check("work_dir: another one is", saving_problems(job) == [], str(saving_problems(job)))

    editor = CodeEditor()
    button = variable_button(editor)
    names, menu = button.names, button.menu()
    items = {names.topLevelItem(i).text(0).strip(): names.topLevelItem(i)
             for i in range(names.topLevelItemCount())}
    check("list: every variable, directive and example, with what it is",
          {*completion.VARIABLES, *completion.EXAMPLES, *(f"# @{d}:" for d in completion.DIRECTIVES)}
          <= set(items) and all(items[name].text(1) for name in completion.VARIABLES))
    menu.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)

    def click(name: str) -> bool:
        menu.popup(QPoint(0, 0))
        QApplication.processEvents()
        item = items[name]
        names.scrollToItem(item)
        QTest.mouseClick(names.viewport(), Qt.MouseButton.LeftButton,
                         pos=names.visualItemRect(item).center())
        shown = menu.isVisible()
        menu.close()
        return shown

    editor.setPlainText("LWLibavVideoSource()\nTrim(0, 9)")
    cursor = editor.textCursor()
    cursor.setPosition(len("LWLibavVideoSource("))
    editor.setTextCursor(cursor)
    closed = not click("input_path")
    check("list: a variable goes in at the cursor", closed and editor.toPlainText()
          == "LWLibavVideoSource(input_path)\nTrim(0, 9)", editor.toPlainText())
    click("# @crop:")
    check("list: a directive on a line of its own, the cursor after it", editor.toPlainText()
          == "# @crop: \nLWLibavVideoSource(input_path)\nTrim(0, 9)"
          and editor.textCursor().position() == len("# @crop: "), editor.toPlainText())
    editor.undo()
    check("list: undone in one step", editor.toPlainText()
          == "LWLibavVideoSource(input_path)\nTrim(0, 9)", editor.toPlainText())
    editor.setPlainText("")
    click("Trim(trim_start, 0)")
    check("list: an example on the empty line", editor.toPlainText() == "Trim(trim_start, 0)")
    still = click(next(name for name in items if items[name].text(1) == ""))
    editor.setReadOnly(True)
    still = click("work_dir") and still
    check("list: a heading, or a script that cannot be edited: nothing", still
          and editor.toPlainText() == "Trim(trim_start, 0)", editor.toPlainText())


def encode_editor_checks(encode) -> None:
    from PySide6.QtWidgets import QMessageBox

    from studio import widgets
    from studio.taskkit import encode_presets
    from studio_tasks.avisynth.core.presets import PresetStore

    editor = encode.create_editor(None)
    seen: list[dict] = []
    editor.edited.connect(seen.append)
    values = encode.default_values()
    editor.set_values(values)
    video, combo = editor.video, editor.video.encode_row.combo

    def marked(name: str) -> bool:
        return "●" in video.rows[name][0].text()

    def shown(name: str) -> bool:
        return not video.rows[name][1].isHidden()

    def pick(name: str) -> None:
        combo.setCurrentIndex(combo.findData(name))
        editor.video.encode_row.chosen.emit()

    check("encode editor: set_values sends nothing", seen == [])
    check("encode editor: no marks for the preset's values",
          not any(marked(name) for name in video.rows))
    check("encode editor: the shared presets", [
        n for n in encode_presets.BUILT_IN if combo.findData(n) < 0] == [])
    check("encode editor: the input's pixel format: none to choose",
          shown("ffv1_as_input") and not shown("ffv1_format") and not shown("custom_args"))
    video.rows["ffv1_as_input"][1].setChecked(False)
    check("encode editor: else one to choose", shown("ffv1_format") and marked("ffv1_as_input")
          and seen[-1]["ffv1_as_input"] is False)
    video.rows["ffv1_threads"][1].setValue(8)
    check("encode editor: an edit sends the values and marks the label",
          seen[-1]["ffv1_threads"] == 8 and marked("ffv1_threads"))
    editor.preset_row.combo.setCurrentIndex(editor.preset_row.combo.findData(""))
    editor._apply_preset()
    check("encode editor: no audio", seen[-1]["audio_preset"] == ""
          and not editor.audio_args.isEnabled() and seen[-1]["ffv1_threads"] == 8)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    pick("FFV1")
    check("encode editor: re-choosing the preset restores it (asked first)",
          seen[-1]["ffv1_threads"] == 0 and seen[-1]["audio_preset"] == "")
    pick("HEVC x265")
    check("encode editor: another preset: its codec's settings, the audio stays",
          seen[-1]["codec"] == "libx265" and seen[-1]["audio_preset"] == ""
          and shown("libx265_format") and not shown("ffv1_threads"))
    check("encode editor: new tasks start with the presets chosen last",
          encode.default_values()["encode_preset"] == "HEVC x265"
          and encode.default_values()["codec"] == "libx265"
          and encode.default_values()["audio_preset"] == "")
    check("encode editor: nothing of the engines' audio settings", "audio_fallback" not in seen[-1]
          and encode.saved_problems(seen[-1]) == [])

    video.rows["libx265_quality"][1].setValue(20.0)
    widgets.ask_name = lambda *a, **k: "Mine"
    video._save_preset()
    from studio.taskkit.registry import REGISTRY
    relay = REGISTRY.get("relayvsr").encodings
    check("encode editor: saved for every task", relay.values("Mine")["libx265_quality"] == 20.0
          and encode_presets.shared().get("Mine").audio_fallback == "stop"
          and seen[-1]["encode_preset"] == "Mine" and not marked("libx265_quality"))
    codec = video.rows["codec"][1]
    codec.setCurrentIndex(codec.findData("copy"))
    check("encode editor: a copy: only the file type; not a preset to save",
          shown("container") and not shown("libx265_quality")
          and not video.encode_row.save_button.isEnabled())
    codec.setCurrentIndex(codec.findData("custom"))
    check("encode editor: one's own options and file type",
          shown("custom_args") and shown("custom_ext") and not shown("container")
          and not video.encode_row.save_button.isEnabled())
    codec.setCurrentIndex(codec.findData("libx265"))
    check("encode editor: back to the preset's codec", video.encode_row.save_button.isEnabled()
          and not marked("codec") and seen[-1]["libx265_quality"] == 20.0)
    video._delete_preset()
    check("encode editor: deleted, the task keeps its settings", relay.values("Mine") is None
          and editor.values["libx265_quality"] == 20.0)

    # The audio's own presets.
    editor.preset_row.combo.setCurrentIndex(editor.preset_row.combo.findData("Copy"))
    editor._apply_preset()
    editor.audio_args.setText("-c:a flac")
    editor.audio_args.editingFinished.emit()
    check("encode editor: an audio edit is marked", seen[-1]["audio_args"] == "-c:a flac"
          and "●" in editor.labels["audio_args"].text())
    widgets.ask_name = lambda *a, **k: "FLAC"
    editor._save_preset()
    check("encode editor: saved as an audio preset", PresetStore().find_audio("FLAC") is not None
          and seen[-1]["audio_preset"] == "FLAC" and "●" not in editor.labels["audio_args"].text()
          and editor.preset_row.delete_button.isEnabled())
    editor._delete_preset()
    check("encode editor: the audio preset deleted, the task keeps its settings",
          PresetStore().find_audio("FLAC") is None and editor.values["audio_args"] == "-c:a flac")
    widgets.ask_name = lambda *a, **k: "Copy"
    warned: list[str] = []
    QMessageBox.warning = staticmethod(lambda *a, **k: warned.append(a[2]))
    editor._save_preset()
    check("encode editor: a built-in name is refused", bool(warned))
    editor.set_read_only(True)
    check("encode editor: read-only", not combo.isEnabled() and not codec.isEnabled()
          and not editor.preset_row.combo.isEnabled() and not editor.audio_args.isEnabled())


if __name__ == "__main__":
    sys.exit(main())
