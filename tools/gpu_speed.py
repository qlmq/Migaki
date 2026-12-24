"""Speed of super-resolution: FlashVSR+ started directly vs as the app's task. Uses the GPU.

    .venv\\Scripts\\python.exe tools\\gpu_speed.py <input> <scratch folder> [rounds]

Both run the same command (the task's: FlashVSR+'s ``inference.run_stream``
with ``--progress-json`` and the default values, 4K: Balanced + AV1 NVENC),
in FlashVSR+'s folder with its Python, alternately (direct, task, direct,
task, ...). Direct: the process is started and its progress lines read. Task: ``run_job`` with one super-resolution task. Prints the wall
time (start to end of the process / task) and FlashVSR+'s own fps (its
'done' event: frames / inference seconds). Outputs are deleted after each run.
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

from studio import project_env  # noqa: E402
from studio.jobs.job import DONE, Job, TaskEntry  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.taskkit.process import hidden_console  # noqa: E402
from studio.taskkit.registry import REGISTRY, load_all  # noqa: E402

PREFIX = "@@progress "


def direct(task, values: dict, source: Path, output: Path, log: Path) -> tuple[float, float]:
    module = sys.modules["studio_tasks.flashvsr"]
    folder, python = module.engine()
    args = task.command(values, str(source), str(output), python)
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
           "NO_COLOR": "1"}
    for key, before in project_env.REPLACED.items():
        if before is None:
            env.pop(key, None)
        else:
            env[key] = before
    begin = time.monotonic()
    process = subprocess.Popen(args, cwd=str(folder), env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               **hidden_console())
    fps = 0.0
    lines = []
    for raw in process.stdout:
        line = raw.decode("utf-8", "replace").rstrip()
        lines.append(line)
        if line.startswith(PREFIX):
            event = json.loads(line[len(PREFIX):])
            if event.get("event") == "done":
                fps = float(event.get("fps") or 0)
    code = process.wait()
    wall = time.monotonic() - begin
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if code != 0:
        raise SystemExit(f"direct run failed: exit {code}")
    return wall, fps


def as_task(values: dict, source: Path, out_dir: Path, root: Path,
            log: Path) -> tuple[float, float, Path]:
    job = output_as(Job(inputs=[str(source)], tasks=[TaskEntry("flashvsr", values)]),
                    "task", folder=str(out_dir))
    begin = time.monotonic()
    run_job(job, threading.Event(), root=root)
    log.write_text("\n".join(job.log) + "\n", encoding="utf-8")
    if job.status != DONE:
        raise SystemExit(f"task run failed: {job.error}")
    task = job.tasks[0]
    fps = task.fps   # FlashVSR+'s 'done' fps
    return time.monotonic() - begin, fps, Path(job.result_path)


def main() -> int:
    source, scratch = Path(sys.argv[1]), Path(sys.argv[2])
    rounds = int(sys.argv[3]) if len(sys.argv) > 3 else 2
    out_dir = scratch / "speed"
    out_dir.mkdir(parents=True, exist_ok=True)
    load_all()
    task = REGISTRY.get("flashvsr")
    values = task.default_values()
    print("values:", task.summary(values), flush=True)
    results = {"direct": [], "task": []}
    for number in range(1, rounds + 1):
        output = out_dir / f"direct{task.output_extension(values, '.mkv')}"
        print(f"round {number} direct: start {time.strftime('%H:%M:%S')}", flush=True)
        wall, fps = direct(task, values, source, output, out_dir / f"direct{number}.log")
        output.unlink(missing_ok=True)
        results["direct"].append((wall, fps))
        print(f"round {number} direct: {wall:.1f} s, {fps:.3f} fps", flush=True)
        print(f"round {number} task: start {time.strftime('%H:%M:%S')}", flush=True)
        wall, fps, path = as_task(values, source, out_dir, scratch / "speed-work",
                                  out_dir / f"task{number}.log")
        path.unlink(missing_ok=True)
        results["task"].append((wall, fps))
        print(f"round {number} task:   {wall:.1f} s, {fps:.3f} fps", flush=True)
    for name, rows in results.items():
        walls = [w for w, _ in rows]
        rates = [f for _, f in rows]
        print(f"{name}: wall {sum(walls) / len(walls):.1f} s (min {min(walls):.1f}), "
              f"fps {sum(rates) / len(rates):.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
