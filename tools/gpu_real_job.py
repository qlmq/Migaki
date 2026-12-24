"""A real job (DVD -> DGIndex -> QTGMC script -> FFV1 encode -> 4K) with
cancels, a failure and resumes. Uses the GPU.

    .venv\\Scripts\\python.exe tools\\gpu_real_job.py <dvd.vob> <scratch folder>

Uses the real data folder (the AviSynth template QTGMC, the encode presets FFV1
and Opus (loudness -23 LUFS), the FlashVSR+ folder in data/tools.json) but
neither reads nor writes the queue; the working folder and the outputs go to
the scratch folder. Steps:
1. cancel during the encode of the script, 2. requeue: the encode runs to the
end, then cancel during super-resolution, 3. requeue with FlashVSR+ made to
fail at start, 4. requeue: DGIndex, the script and the encode are reused and
the job finishes. A copy of the intermediate file is kept (for tools/gpu_speed.py).

    ... gpu_real_job.py <dvd.vob> <scratch folder> --cpu

runs steps 1 and 2 without super-resolution (no GPU): the encode is the last task.

    ... gpu_real_job.py <dvd.vob> <scratch folder> --three

instead runs DGIndex, AviSynth, the encode, the example command task
(examples/tasks/hqdn3d, ffmpeg on the CPU) and super-resolution.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from checklib import output_as  # noqa: E402
if "--three" in sys.argv:
    os.environ["STUDIO_TASK_PATH"] = str(ROOT / "examples" / "tasks")

from studio.jobs.job import CANCELED, DONE, FAILED, RUNNING, Job, TaskEntry  # noqa: E402
from studio.jobs.plan import work_dir  # noqa: E402
from studio.jobs.runner import TASK_RULE, run_job  # noqa: E402
from studio.taskkit.registry import REGISTRY, load_all  # noqa: E402

FAILURES: list[str] = []


def reused(log: str) -> set[int]:
    """The numbers of the tasks the run reused (their part of the log says so)."""
    found, number = set(), 0
    for line in log.splitlines():
        if line.startswith(TASK_RULE + " ["):
            number = int(line[len(TASK_RULE) + 2:].split("/")[0])
        elif line.startswith("Reusing "):
            found.add(number)
    return found


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("OK  " if ok else "NG  ") + name + (f"  ({detail})" if detail else ""), flush=True)
    if not ok:
        FAILURES.append(name)


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                          "stream=codec_type,codec_name,width,height,pix_fmt,nb_read_frames,"
                          "r_frame_rate", "-of", "json", str(path)],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    streams = json.loads(out or "{}").get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"), {})
    audio = [s["codec_name"] for s in streams if s["codec_type"] == "audio"]
    return {"codec": video.get("codec_name"), "size": f"{video.get('width')}x{video.get('height')}",
            "pix_fmt": video.get("pix_fmt"), "frames": int(video.get("nb_read_frames") or 0),
            "rate": video.get("r_frame_rate"), "audio": audio}


def run_until(job: Job, root: Path, cancel_when=None) -> float | None:
    """Run the job; when ``cancel_when(job)`` turns true, cancel it. Seconds from
    the cancel to the end (None without a cancel)."""
    event = threading.Event()
    thread = threading.Thread(target=run_job, args=(job, event), kwargs={"root": root})
    thread.start()
    asked = None
    while thread.is_alive():
        thread.join(0.5)
        if cancel_when and asked is None and job.status == RUNNING and cancel_when(job):
            asked = time.monotonic()
            event.set()
    return None if asked is None else time.monotonic() - asked


def main() -> int:
    source, scratch = Path(sys.argv[1]), Path(sys.argv[2])
    root = scratch / "work"
    out_dir = scratch / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    load_all()
    index = REGISTRY.get("dgindex")
    avs, encode, vsr = REGISTRY.get("avisynth"), REGISTRY.get("ffmpeg"), REGISTRY.get("flashvsr")
    from studio_tasks.avisynth.core.presets import PresetStore
    from studio_tasks.avisynth.encode import audio_values

    store = PresetStore()
    avs_values = avs.new_job_values({**avs.default_values(), "template": "QTGMC"}, [str(source)])
    encode_values = encode.video_values("FFV1") \
        | audio_values(store.find_audio("Opus (loudness -23 LUFS)"))
    vsr_values = vsr.default_values()   # 4K: Balanced + AV1 NVENC
    print("tasks:", index.tr(index.label), "->", avs.summary(avs_values), "->",
          encode.summary(encode_values), "->", vsr.summary(vsr_values), flush=True)
    if "--three" in sys.argv:
        return three(source, root, out_dir, avs_values, encode_values, vsr_values)
    cpu = "--cpu" in sys.argv
    tasks = [TaskEntry("dgindex", {}), TaskEntry("avisynth", avs_values),
             TaskEntry("ffmpeg", encode_values)]
    if not cpu:
        tasks.append(TaskEntry("flashvsr", vsr_values))
    job = output_as(Job(inputs=[str(source)], tasks=tasks), folder=str(out_dir))
    folder = work_dir(job, root)

    # 1. cancel while the script is encoded
    took = run_until(job, root, lambda j: j.current_task == 2 and j.tasks[2].frames_done >= 30)
    check(f"1. canceled during the encode in {took:.1f}s", job.status == CANCELED
          and job.current_task == 2 and took is not None and took < 10, job.error)
    check("1. DGIndex and the script are done", job.tasks[0].status == DONE
          and job.tasks[0].output.endswith(".d2v") and job.tasks[1].status == DONE
          and job.tasks[1].output.endswith(".avs"), job.tasks[1].output)
    check("1. the working folder is kept (DGIndex files)",
          any(folder.rglob("*.d2v")), str(sorted(p.name for p in folder.rglob("*"))))
    check("1. no partial file left", not list(folder.glob(".*partial*"))
          and not list(out_dir.glob(".*")), str(list(folder.glob(".*partial*"))))

    # 2. requeue: the encode to the end (and, with the GPU, cancel super-resolution
    # after its first chunk)
    job.requeue()
    took = run_until(job, root, None if cpu else
                     lambda j: j.current_task == 3 and j.tasks[3].frames_done > 0)
    seconds = (job.tasks[2].finished or 0) - (job.tasks[2].started or 0)
    log = "\n".join(job.log)    # (this run's lines: cleared when a run starts)
    check("2. DGIndex and the script were reused", reused(log) == {1, 2}, log[:600])
    check(f"2. encode done ({seconds:.0f}s)", job.tasks[2].status == DONE, job.tasks[2].error)
    encoded = Path(job.result_path if cpu else job.tasks[2].output)
    info = probe(encoded)
    check("2. encoded: FFV1 960x540 10-bit, 360 frames, Opus",
          info["codec"] == "ffv1" and info["size"] == "960x540"
          and info["pix_fmt"] == "yuv420p10le" and info["frames"] == 360
          and info["audio"] == ["opus"], str(info))
    if cpu:
        check("2. the working folder is removed", not folder.exists())
        print(f"{len(FAILURES)} failed" if FAILURES else "all OK")
        return 1 if FAILURES else 0
    keep = scratch / f"intermediate{encoded.suffix}"
    shutil.copy2(encoded, keep)
    check(f"2. canceled during super-resolution in {took:.1f}s", job.status == CANCELED
          and job.current_task == 3 and took is not None and took < 15, job.error)
    check("2. no partial output next to the outputs", not list(out_dir.glob(".*")),
          str(list(out_dir.glob(".*"))))
    check("2. the intermediate is kept", encoded.is_file())

    # 3. requeue with FlashVSR+ failing at start (no python)
    module = sys.modules["studio_tasks.flashvsr"]
    real_engine = module.engine
    module.engine = lambda: (real_engine()[0], str(scratch / "missing" / "python.exe"))
    job.requeue()
    run_until(job, root)
    module.engine = real_engine
    check("3. failed in super-resolution", job.status == FAILED and job.current_task == 3,
          job.error)
    check("3. the intermediate is still kept", encoded.is_file())

    # 4. requeue: reuse DGIndex, the script and the encode, finish
    job.requeue()
    started = time.monotonic()
    run_until(job, root)
    total = time.monotonic() - started
    log = "\n".join(job.log)
    check("4. DGIndex, the script and the encode were reused", reused(log) == {1, 2, 3},
          log[:600])
    check(f"4. done ({total:.0f}s, {job.tasks[3].fps:.3f} fps)", job.status == DONE, job.error)
    result = Path(job.result_path) if job.result_path else None
    info = probe(result) if result else {}
    check("4. output: AV1 3840x2160, 360 frames, Opus copied",
          info.get("codec") == "av1" and info.get("size") == "3840x2160"
          and info.get("frames") == 360 and info.get("audio") == ["opus"], str(info))
    check("4. the working folder is removed", not folder.exists())
    for line in job.log:
        if "fps" in line.lower() and ("done" in line.lower() or "frames" in line.lower()):
            print("    log:", line[:160])
    print(f"{len(FAILURES)} failed" if FAILURES else "all OK")
    return 1 if FAILURES else 0


def three(source: Path, root: Path, out_dir: Path, avs_values: dict, encode_values: dict,
          vsr_values: dict) -> int:
    denoise = REGISTRY.get("hqdn3d")
    check("three: the example command task loads", denoise is not None, "\n".join(REGISTRY.problems))
    job = output_as(Job(inputs=[str(source)],
              tasks=[TaskEntry("dgindex", {}), TaskEntry("avisynth", avs_values),
                     TaskEntry("ffmpeg", encode_values),
                     TaskEntry("hqdn3d", denoise.default_values()),
                     TaskEntry("flashvsr", vsr_values)]), "three", folder=str(out_dir))
    run_until(job, root)
    check(f"three: done ({job.tasks[4].fps:.3f} fps)", job.status == DONE, job.error)
    statuses = [t.status for t in job.tasks]
    check("three: every task ran", statuses == [DONE] * 5, str(statuses))
    log = "\n".join(job.log)
    check("three: hqdn3d read the encode's output", "03-ffmpeg" in log.split("[4/5]")[1][:400]
          if "[4/5]" in log else False)
    info = probe(Path(job.result_path)) if job.result_path else {}
    check("three: output AV1 3840x2160, 360 frames, audio", info.get("codec") == "av1"
          and info.get("size") == "3840x2160" and info.get("frames") == 360
          and len(info.get("audio", [])) == 1, str(info))
    print(f"{len(FAILURES)} failed" if FAILURES else "all OK")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
