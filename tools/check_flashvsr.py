"""Checks of the FlashVSR+ task (studio/tasks/flashvsr) with a fake engine.

    .venv\\Scripts\\python.exe tools\\check_flashvsr.py

No GPU: tools/test_tasks/fake_flashvsr stands in for the FlashVSR+ folder
(run_stream's progress JSON, cancel on stdin, temporary files; its video is made with
the app's ffmpeg, which must be on PATH). Uses a temporary data folder. Prints OK / NG
per check. The match with FlashVSR+'s parser is checked separately by
studio/tasks/flashvsr/check_options.py.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from checklib import ROOT, check, finish, output_as, run_hidden, scratch

TEMP = scratch("studio-check-d-")
FAKE = ROOT / "tools" / "test_tasks" / "fake_flashvsr"

from studio import tools as app_tools  # noqa: E402
from studio.jobs.job import CANCELED, DONE, FAILED, Job, TaskEntry  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.paths import data_dir  # noqa: E402
from studio.taskkit import encode_presets, engine  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

WORK = TEMP / "work"


FFMPEG = app_tools.resolve("ffmpeg") or ""


def set_engine(folder: Path | None) -> None:
    tools = {"flashvsr_python": sys.executable.replace("pythonw.exe", "python.exe"),
             "ffmpeg": FFMPEG}
    if folder is not None:
        tools["flashvsr"] = str(folder)
    data_dir().mkdir(parents=True, exist_ok=True)
    (data_dir() / "tools.json").write_text(json.dumps(tools), encoding="utf-8")


def make_clip(path: Path) -> Path:
    """2 s at 24 fps (48 frames) with two audio tracks of 2.5 s."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=size=64x48:rate=24:duration=2", "-f", "lavfi", "-i",
                    "sine=frequency=500:duration=2.5", "-f", "lavfi", "-i",
                    "sine=frequency=800:duration=2.5", "-map", "0:v", "-map", "1:a",
                    "-map", "2:a", "-c:v", "mpeg4", "-c:a", "aac",
                    str(path)], check=True, stdin=subprocess.DEVNULL)
    return path


def streams(path: Path) -> list[dict]:
    ffprobe = app_tools.resolve("ffprobe")
    out = run_hidden([ffprobe, "-v", "error", "-show_entries",
                      "stream=codec_type,duration", "-of", "json", str(path)])
    return json.loads(out or "{}").get("streams", [])


def run(values: dict, inputs: list[Path], mode: str = "ok", event: threading.Event | None = None,
        name: str = "out") -> Job:
    os.environ["FAKE_FLASHVSR"] = mode
    os.environ["FAKE_FLASHVSR_RECORD"] = str(TEMP / f"{name}.args.json")
    job = output_as(Job(inputs=[str(p) for p in inputs], tasks=[TaskEntry("flashvsr", values)]),
                    name)
    run_job(job, event or threading.Event(), root=WORK)
    return job


def value_checks(task) -> None:
    values = task.default_values()
    check("defaults: the app's default presets", values["preset"] == "4K: Balanced"
          and values["encode_preset"] == "AV1 NVENC" and values["codec"] == "av1_nvenc"
          and values["split"] == "full_frame" and values["height"] == 2160, str(
              {k: values.get(k) for k in ("preset", "encode_preset", "codec", "split")}))
    check("summary: as the other engines', preset, height, encoding",
          task.summary(values) == "4K: Balanced · 2160p · AV1 NVENC", task.summary(values))
    changed = {**values, "seed": 5}
    check("summary: * after a change",
          task.summary(changed) == "4K: Balanced* · 2160p · AV1 NVENC", task.summary(changed))
    check("extension: .mp4, for FFV1 too", task.output_extension(values, ".avi") == ".mp4"
          and task.output_extension({**values, "codec": "ffv1"}, ".avi") == ".mp4")
    chosen = {**values, "codec": "ffv1", "container": ".mp4"}
    check("file type: chosen, not passed as an option; part of the encoding presets",
          task.output_extension(chosen, ".avi") == ".mp4"
          and task.output_extension({**values, "container": ".mkv"}, ".avi") == ".mkv"
          and not any("container" in a or a == ".mp4" for a in task.command(chosen, "i", "o", "py"))
          and task.video_name(chosen) == "engine.mp4"
          and "container" in task.encodings.values("FFV1"))
    check("fingerprint: preset names do not count",
          task.fingerprint(values) == task.fingerprint({**values, "preset": "x"}))
    check("fingerprint: options count", task.fingerprint(values) != task.fingerprint(changed))
    command = task.command(values, "in.mp4", "out.mp4", "py")
    check("command: run_stream with the protocol and the preset's options, no audio",
          command[:6] == ["py", "-u", "-m", "inference.run_stream", "--progress-json",
                          "--no-audio"] and "--audio-fallback" not in command
          and "--full-frame" in command and command[command.index("--input") + 1] == "in.mp4"
          and command[command.index("--output") + 1] == "out.mp4"
          and command[command.index("--video-codec") + 1] == "av1_nvenc"
          and "preset" not in " ".join(command[5:]).replace("--video-preset", ""), str(command))
    start = command.index("--video-codec")
    check("command: the encoding written out, not what the codec has no option for",
          command[start:start + 10] == [
              "--video-codec", "av1_nvenc", "--video-pix-fmt", "yuv420p10le", "--video-preset",
              "p7", "--video-quality", "20", "--video-tune", "uhq"]
          and f"--nvenc-options={encode_presets.NVENC}" in command, str(command))
    extra = task.command({**values, "codec": "libx265", "libx265_params": "aq-mode=3",
                          "libx264_params": "x=1", "extra_args": "--video-threads 8"},
                         "i", "o", "py")
    check("command: only the chosen codec's parameters; the free text last",
          "--x265-params=aq-mode=3" in extra and not any("x264-params" in a for a in extra)
          and extra[-2:] == ["--video-threads", "8"], str(extra))
    process = {k: v for k, v in values.items() if k in task.presets.keys}
    old = {**process, "preset": "4K: Balanced", "encode_preset": "AV1 NVENC",
           "video_codec": "av1_nvenc", "video_preset": None, "video_quality": 24.0,
           "video_tune": None, "video_pix_fmt": "p010le", "video_threads": None,
           "nvenc_options": "-bf 3", "x265_params": "", "x264_params": "", "svtav1_params": "",
           "container": ".mkv", "audio_fallback": "flac"}
    new = task.upgrade_values(old)
    check("saved before the shared encoding page: the same settings", task.saved_problems(new) == []
          and (new["codec"], new["av1_nvenc_preset"], new["av1_nvenc_quality"],
               new["av1_nvenc_format"], new["av1_nvenc_params"], new["container"],
               new["audio_fallback"]) == ("av1_nvenc", "p7", 24.0, "yuv420p10le",
                                          f"{encode_presets.NVENC} -bf 3", ".mkv", "flac")
          and task.summary(new) == "4K: Balanced · 2160p · AV1 NVENC*"
          and task.upgrade_values(new) == new
          and task.summary(task.upgrade_values({**old, "video_quality": None, "nvenc_options": "",
                                                "container": "auto", "audio_fallback": "stop"}))
          == "4K: Balanced · 2160p · AV1 NVENC", str(task.saved_problems(new)) + task.summary(new))
    check("saved with the Serial Tiny Decoder option (until 2026-12-22): its mode instead",
          task.upgrade_values({**values, "serial_tiny_decoder": False}) == values
          and task.upgrade_values({**values, "serial_tiny_decoder": True})["tiny_decoder_mode"]
          == "serial" and task.saved_problems(task.upgrade_values(
              {**values, "serial_tiny_decoder": True})) == [])
    check("KV prefetch only with pinned host memory (FlashVSR+ ignores it without)",
          task_option("kv_prefetch").is_enabled({**values, "split": "tile"})
          and not task_option("kv_prefetch").is_enabled(
              {**values, "split": "tile", "pin_host_memory": False}))
    earlier = {k.replace("_params", "_parameters"): "" if k.endswith("_params") else v
               for k, v in values.items()}
    check("saved while the tuning was the engine's: the same, written out",
          task.upgrade_values(earlier) == values and task.upgrade_values(
              {**earlier, "av1_nvenc_parameters": "-bf 3"})["av1_nvenc_params"]
          == f"{encode_presets.NVENC} -bf 3")
    check("problems: no size", task.problems({**values, "height": None, "width": None}) != [])
    check("saved: an unknown option is a problem", task.saved_problems({"nope": 1}) != [])
    check("saved: a wrong type is a problem", task.saved_problems({"seed": "x"}) != [])
    check("saved: today's values are fine", task.saved_problems(values) == [])


def task_option(key: str):
    return sys.modules["studio_tasks.flashvsr.options"].OPTION_BY_KEY[key]


def queue_checks(task) -> None:
    from studio import data_files
    from studio.jobs import store

    job = Job(inputs=["C:/x.mp4"], tasks=[TaskEntry("flashvsr", {**task.default_values(),
                                                                 "old_option": True})])
    store.save_queue([job])
    data_files.LOAD_PROBLEMS.clear()
    loaded = store.load_queue()
    check("queue: values of another version are set aside", loaded == []
          and any("old_option" in p for p in data_files.LOAD_PROBLEMS), str(data_files.LOAD_PROBLEMS))
    store.save_queue([Job(inputs=["C:/x.mp4"], tasks=[TaskEntry("flashvsr", task.default_values())])])
    check("queue: today's values load", len(store.load_queue()) == 1)


def main() -> int:
    set_engine(FAKE)
    REGISTRY.load(task_directories())
    task = REGISTRY.get("flashvsr")
    check("load: flashvsr", task is not None, "\n".join(REGISTRY.problems))
    if task is None:
        return 1
    value_checks(task)
    queue_checks(task)
    if not FFMPEG:
        check("ffmpeg on PATH (the fake engine's video, the app's audio)", False)
        return 1
    os.environ["FAKE_FFMPEG"] = FFMPEG
    source = make_clip(TEMP / "in.mkv")
    values = task.default_values()

    os.environ["STUDIO_ENV_CHECK"] = "from the app"
    job = run(values, [source], name="ok")
    entry = job.tasks[0]
    check("ok: done", job.status == DONE, job.error)
    check("ok: progress", (entry.frames_done, entry.frames_total) == (48, 48),
          f"{entry.frames_done}/{entry.frames_total}")
    check("ok: fps from the chunks (not the done event's)", entry.fps > 0, str(entry.fps))
    out = Path(job.result_path or "")
    check("ok: output with the codec's extension", out.name == "ok.mp4" and out.exists(), str(out))
    record = json.loads((TEMP / "ok.args.json").read_text())
    video = record["args"][record["args"].index("--output") + 1]
    check("ok: --input, --no-audio and the video in the task's folder",
          record["args"][record["args"].index("--input") + 1] == str(source)
          and "--no-audio" in record["args"] and Path(video).name == "engine.mp4"
          and Path(video).parent.name == "flashvsr", str(record["args"]))
    check("ok: run in the engine folder with unbuffered output",
          Path(record["cwd"]) == FAKE and record["env"]["PYTHONUNBUFFERED"] == "1"
          and record["env"]["NO_COLOR"] == "1", str(record))
    check("ok: TEMP and the compile cache left as they are (FlashVSR+'s .env sets TEMP)",
          record["env"]["TEMP"] == os.environ.get("TEMP")
          and record["env"]["TORCHINDUCTOR_CACHE_DIR"] == os.environ.get("TORCHINDUCTOR_CACHE_DIR"),
          str(record["env"]))
    check("ok: the app's environment is kept", record["env"]["STUDIO_ENV_CHECK"] == "from the app")
    check("ok: summary line in the log", any("48 frames" in line and "VRAM peak 9.5" in line
                                             and "RAM peak 12.0" in line for line in job.log),
          str(job.log[-4:]))
    check("ok: no progress JSON in the log", not any("@@progress" in line for line in job.log))
    kinds = [s["codec_type"] for s in streams(out)]
    check("ok: the video and both audio tracks of the input", kinds == ["video", "audio", "audio"],
          str(kinds))
    check("ok: the index first (.mp4)", out.read_bytes().find(b"moov") < out.read_bytes().find(b"mdat"))

    job = run({**values, "audio": False}, [source], name="silent")
    kinds = [s["codec_type"] for s in streams(Path(job.result_path or "x"))]
    check("audio off: the video only", job.status == DONE and kinds == ["video"],
          f"{job.error} {kinds}")

    job = run({**values, "codec": "ffv1", "encode_preset": "FFV1"}, [source], name="lossless")
    check("ffv1: .mp4", Path(job.result_path or "").suffix == ".mp4", str(job.result_path))
    job = run({**values, "codec": "ffv1", "container": ".mkv"}, [source], name="lossless-mkv")
    check("ffv1: .mkv when chosen", Path(job.result_path or "").name == "lossless-mkv.mkv",
          f"{job.error} {job.result_path}")
    lossless = json.loads((TEMP / "lossless.args.json").read_text())["args"]
    check("ffv1 .mp4: the engine's video is .mp4 too",
          Path(lossless[lossless.index("--output") + 1]).name == "engine.mp4", str(lossless))

    job = run(values, [source], mode="estimate", name="estimate")
    check("estimate: the exact count replaces it", job.status == DONE
          and job.tasks[0].frames_total == 48, f"{job.error} {job.tasks[0].frames_total}")

    job = run({**values, "max_frames": 20}, [source], name="max")
    out = Path(job.result_path or "x")
    length = {s["codec_type"]: float(s.get("duration") or 0) for s in streams(out)}
    check("max frames passed, the audio cut at the video's end", job.status == DONE
          and job.tasks[0].frames_done == 20 and abs(length.get("audio", 0) - 20 / 24) < 0.1,
          f"{job.status} {job.tasks[0].frames_done} {length}")

    job = run(values, [source], mode="fail", name="fail")
    check("fail: failed with the exit code and FlashVSR+'s reason", job.status == FAILED
          and "exit code 1" in job.error and "RuntimeError: fake failure in chunk 2" in job.error,
          job.error)
    check("fail: the temporary file it announced is removed",
          not list((WORK / job.id / "flashvsr").glob(".*cache*")))
    check("fail: nothing at the output", not (source.parent / "fail.mp4").exists())

    job = run(values, [source], mode="nodone", name="nodone")
    check("no done event: the video is used (as for the other engines)", job.status == DONE,
          job.error)

    second = TEMP / "in2.mp4"
    second.write_bytes(b"2")
    job = run(values, [source, second], name="two")
    check("two inputs: done with the first one", job.status == DONE
          and any("using the first of the 2 inputs" in line for line in job.log), job.error)
    record = json.loads((TEMP / "two.args.json").read_text())
    check("two inputs: --input is the first", record["args"][record["args"].index("--input") + 1]
          == str(source), str(record["args"]))

    os.environ["FAKE_FLASHVSR_CHUNK"] = "0.3"
    os.environ["FAKE_FLASHVSR_FRAMES"] = "100000"
    check("cancel: the engines' timeout (10 s), not 30", engine.CANCEL_TIMEOUT == 10.0)
    for mode, limit in (("ok", 2.0), ("hang", 4.0)):
        engine.CANCEL_TIMEOUT = 1.5
        event = threading.Event()
        holder: list[Job] = []
        thread = threading.Thread(target=lambda: holder.append(run(values, [source], mode, event,
                                                                   f"cancel-{mode}")))
        thread.start()
        time.sleep(1.5)
        begin = time.monotonic()
        event.set()
        thread.join(30)
        took = time.monotonic() - begin
        job = holder[0] if holder else None
        name = "cancel" if mode == "ok" else "cancel ignored"
        check(f"{name}: canceled in {took:.1f}s", job is not None and job.status == CANCELED
              and took < limit, f"{job and job.status}")
        leftovers = list((WORK / job.id / "flashvsr").glob(".*cache*")) if job else []
        check(f"{name}: the temporary file is gone", leftovers == [], str(leftovers))
        if mode == "hang":
            check("cancel ignored: killed after the timeout",
                  any("killed" in line for line in job.log))
    os.environ["FAKE_FLASHVSR_CHUNK"] = "0.05"
    os.environ["FAKE_FLASHVSR_FRAMES"] = "48"
    engine.CANCEL_TIMEOUT = 10.0

    set_engine(None)
    job = run(values, [source], name="noengine")
    check("no engine: refused before it starts, with how to set it up",
          job.status == FAILED and "flashvsr" in job.error
          and "Preferences > Tools" in job.error and job.tasks[0].started is None, job.error)
    set_engine(FAKE)

    editor_checks(task)
    return finish(TEMP)


def editor_checks(task) -> None:
    from PySide6.QtWidgets import QApplication, QMessageBox

    from studio import widgets

    QApplication.instance() or QApplication([])
    editor = task.create_editor(None)
    seen: list[dict] = []
    editor.edited.connect(seen.append)
    titles: list[list] = []
    editor.page_titles_changed.connect(titles.append)
    values = task.default_values()
    editor.set_values(values)
    check("editor: set_values sends nothing", seen == [])
    combo, encode = editor.preset_row.combo, editor.encoding.encode_row.combo
    check("editor: the presets are shown", combo.currentText() == "4K: Balanced"
          and encode.currentText() == "AV1 NVENC")
    editor.fields["seed"].edited.emit(9)
    check("editor: an edit sends every value", seen and seen[-1]["seed"] == 9
          and seen[-1]["preset"] == "4K: Balanced" and len(seen[-1]) == len(values))
    check("editor: ● on the changed label and its page's title", "●" in editor.labels["seed"].text()
          and titles and "●" in titles[-1][0] and "●" not in titles[-1][1], str(titles[-1:]))
    editor.encoding.rows["av1_nvenc_quality"][3](24.0)
    editor.encoding._changed()
    check("editor: the encoding's edits: sent with the rest, ● on its title",
          seen[-1]["av1_nvenc_quality"] == 24.0 and seen[-1]["seed"] == 9
          and "●" in titles[-1][1], str(titles[-1:]))
    editor.fields["seed"].edited.emit(10)
    check("editor: and kept by the next processing edit", seen[-1]["av1_nvenc_quality"] == 24.0
          and seen[-1]["seed"] == 10 and len(seen[-1]) == len(values))
    # Choosing another preset over a changed value asks first.
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    combo.setCurrentIndex(combo.findText("FHD: Quality"))
    editor._apply_preset()
    check("editor: a preset applies its options, not the encoding", seen[-1]["preset"]
          == "FHD: Quality" and seen[-1]["height"] == 1080 and seen[-1]["seed"] == 1
          and seen[-1]["av1_nvenc_quality"] == 24.0, str(seen[-1].get("height")))
    encode.setCurrentIndex(encode.findData("FFV1"))
    editor.encoding._apply_preset(editor.encoding.lists[0])
    check("editor: the encoding preset is separate", seen[-1]["codec"] == "ffv1"
          and seen[-1]["preset"] == "FHD: Quality" and seen[-1]["encode_preset"] == "FFV1")
    editor.fields["seed"].edited.emit(5)
    widgets.ask_name = lambda *a, **k: "Mine"
    editor._save_preset()
    file = data_dir() / "tasks" / "flashvsr" / "presets.json"
    saved = json.loads(file.read_text())["presets"]
    check("editor: save a preset to data/tasks/flashvsr, without the encoding", "Mine" in saved
          and saved["Mine"]["seed"] == 5 and "codec" not in saved["Mine"]
          and seen[-1]["preset"] == "Mine", str(saved))
    widgets.ask_name = lambda *a, **k: "4K: Balanced"
    QMessageBox.information = QMessageBox.warning = staticmethod(lambda *a, **k: None)
    before = len(seen)
    editor._save_preset()
    check("editor: a built-in preset is not overwritten", len(seen) == before
          and "4K: Balanced" not in json.loads(file.read_text())["presets"])
    combo.setCurrentIndex(combo.findText("Mine"))
    editor._delete_preset()
    check("editor: delete a preset", "Mine" not in task.presets.names())
    editor.set_read_only(True)
    check("editor: read-only", not editor.fields["seed"].widget.isEnabled()
          and not combo.isEnabled() and not encode.isEnabled())
    editor.set_values({**values, "split": "none"})
    editor.set_read_only(False)
    options = sys.modules["studio_tasks.flashvsr.options"].OPTIONS
    for split in ("none", "tile"):
        editor.set_values({**values, "split": split})
        wrong = [o.key for o in options
                 if editor.labels[o.key].isHidden() == o.is_enabled(editor.values)]
        check(f"editor ({split}): what does not apply is hidden, the rest shown", not wrong
              and editor.fields["tile_height"].widget.isHidden() == (split == "none"), str(wrong))
        sections = {g: s.isHidden() for g, s in editor.groups.items()}
        check(f"editor ({split}): a section without a row shown is hidden", all(
            hidden == (not any(o.is_enabled(editor.values) for o in options if o.group == g))
            for g, hidden in sections.items()), str(sections))
        rows = {name: title.isHidden() == all(editor.labels[k].isHidden() for k in keys)
                for name, (title, _line, keys) in editor.rows.items()}
        check(f"editor ({split}): a shared row's title only with a box shown", all(rows.values())
              and all(editor.pairs[k].isHidden() == editor.labels[k].isHidden()
                      for _t, _l, keys in editor.rows.values() for k in keys), str(rows))
    editor.set_read_only(True)
    editor.set_values({**values, "split": "none"})
    check("editor: read-only hides them too", editor.fields["tile_height"].widget.isHidden())
    editor.set_read_only(False)


if __name__ == "__main__":
    sys.exit(main())
