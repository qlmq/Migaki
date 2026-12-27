"""Run the engine tasks (FlashVSR+, ReCaVSR, RelayVSR, RTX VSR, SeedVR2, SwiftVR) for real on the GPU.

    .venv\\Scripts\\python.exe tools\\gpu_engines.py <input> <scratch> [engine ...]
        [--preset name] [--encode name] [--set name=value ...] [--cancel-after <seconds>]
        [--tool name=path ...]

Uses a data folder in <scratch> with the engine, ffmpeg and ffprobe paths of the
real data/tools.json and engines/ (nothing else of it), runs one job per engine with the
task's defaults (``--preset`` takes a preset's values, ``--encode`` a shared encoding
preset's, e.g. ``--encode "HEVC NVENC"``, ``--set`` changes values, e.g.
``--set scale=2``), shows the progress as the job list does when it changes and prints
the time, the frames and fps the task counted, the peak VRAM the whole GPU
used (nvidia-smi, every 0.5 s; other programs' use included) and the output's
streams. ``--tool`` is for an engine that is not in tools.json yet, e.g. ``--tool
seedvr=<its folder>``. ``--cancel-after`` cancels each job after that many seconds and checks
that the engine's processes and files are gone. Ask before running it: it uses the GPU.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from checklib import output_as  # noqa: E402
REAL_TOOLS = json.loads((ROOT / "data" / "tools.json").read_text(encoding="utf-8"))
if (ROOT / "engines").is_dir():        # those installed or put there need no path
    REAL_TOOLS = {**{p.name: str(p) for p in (ROOT / "engines").iterdir() if p.is_dir()},
                  **REAL_TOOLS}
SCRATCH = Path(sys.argv[2])
os.environ["STUDIO_HOME"] = str(SCRATCH / "home")
os.environ.pop("STUDIO_TASK_PATH", None)

from studio import tools  # noqa: E402
from studio.job_list import progress_parts  # noqa: E402
from studio.jobs.job import RUNNING, Job, TaskEntry  # noqa: E402
from studio.jobs.model import job_row  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.paths import data_dir  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

ENGINES = ("flashvsr", "recavsr", "relayvsr", "rtxvsr", "seedvr", "swiftvr")


class VramWatch(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.peak = 0
        self.stop = threading.Event()

    def run(self):
        while not self.stop.is_set():
            out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used",
                                  "--format=csv,noheader,nounits"], capture_output=True,
                                 text=True, stdin=subprocess.DEVNULL).stdout
            try:
                self.peak = max(self.peak, int(out.split()[0]))
            except (ValueError, IndexError):
                pass
            self.stop.wait(0.5)


def python_processes() -> set[int]:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq python.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, stdin=subprocess.DEVNULL).stdout.decode("mbcs", "replace")
    found = set()
    for line in out.splitlines():
        parts = line.strip().strip('"').split('","')
        if len(parts) > 1 and parts[1].isdigit():
            found.add(int(parts[1]))
    return found


def streams(path: str) -> str:
    out = subprocess.run([tools.resolve("ffprobe"), "-v", "error", "-count_frames",
                          "-show_entries", "stream=codec_type,codec_name,width,height,pix_fmt,"
                          "nb_read_frames,channels", "-of", "compact=p=0:nk=0", path],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    return " / ".join(out.split())


def value(text: str):
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            pass
    return {"true": True, "false": False}.get(text.lower(), text)


def main() -> int:
    source = Path(sys.argv[1])
    args = sys.argv[3:]
    changes, cancel_after, wanted, preset, encode = {}, None, [], None, None
    while args:
        item = args.pop(0)
        if item == "--set":
            name, _, text = args.pop(0).partition("=")
            changes[name] = value(text)
        elif item == "--tool":
            name, _, REAL_TOOLS[name] = args.pop(0).partition("=")
        elif item == "--preset":
            preset = args.pop(0)
        elif item == "--encode":
            encode = args.pop(0)
        elif item == "--cancel-after":
            cancel_after = float(args.pop(0))
        else:
            wanted.append(item)
    table = {k: v for k, v in REAL_TOOLS.items()
             if k.split("_")[0] in ENGINES or k in ("ffmpeg", "ffprobe")}
    data_dir().mkdir(parents=True, exist_ok=True)
    (data_dir() / "tools.json").write_text(json.dumps(table), encoding="utf-8")
    REGISTRY.load(task_directories())
    for type_id in wanted or ENGINES:
        task = REGISTRY.get(type_id)
        chosen = {**(task.presets.values(preset) or {}), "preset": preset} if preset else {}
        values = {**task.default_values(), **chosen}
        if encode:
            settings = task.encodings.values(encode) if task.encodings else None
            if settings is None:
                print(f"{type_id}: no encoding preset {encode!r} it can use")
                return 1
            values.update(settings, encode_preset=encode)
        values.update({k: v for k, v in changes.items() if k in values})
        job = output_as(Job(inputs=[str(source)], tasks=[TaskEntry(type_id, values)]),
                        f"{source.stem}-{type_id}", folder=str(SCRATCH / "out"))
        before = python_processes()
        watch = VramWatch()
        watch.start()
        canceled = threading.Event()
        if cancel_after is not None:
            threading.Timer(cancel_after, canceled.set).start()
        started = time.monotonic()
        lines: list[str] = []
        shown = [""]

        def update(current: Job) -> None:
            text = progress_parts(job_row(current))[1] if current.status == RUNNING else ""
            if text and text != shown[0]:
                shown[0] = text
                print(f"   {time.monotonic() - started:6.1f} s  {text}", flush=True)

        print(f"-- {type_id}: {task.summary(values)}")
        run_job(job, canceled, update, lambda _j, line: lines.append(line), root=SCRATCH / "work")
        took = time.monotonic() - started
        watch.stop.set()
        watch.join()
        time.sleep(1.0)
        left = python_processes() - before
        entry = job.tasks[0]
        print(f"== {type_id}: {job.status} in {took:.1f} s, frames {entry.frames}, "
              f"task fps {entry.fps or 0:.2f}, GPU peak {watch.peak} MiB, "
              f"python left {sorted(left) or 'none'}")
        if job.error:
            print("   error: " + job.error)
        for line in lines:
            if any(key in line for key in ("Traceback", "Error", "error", "keeps all",
                                           "leaves out", "crops", "Saved", "OutOfMemory",
                                           "Done in", "Failed after", "canceled", "Canceled",
                                           "warn", "Warn", "exit code", "inference",
                                           "Memory:", "Encoder:", "Input colors:",
                                           "Output size:", "torch.compile:", "Model:")):
                print("   | " + line[:300])
        if job.result_path and Path(job.result_path).is_file():
            print("   output: " + streams(job.result_path))
        files = [p.name for p in (SCRATCH / "work" / job.id).rglob("*") if p.is_file()]
        print(f"   files left in the job's folder: {files or 'none'}")
        (SCRATCH / f"{type_id}.log").write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
