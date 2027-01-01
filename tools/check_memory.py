"""Checks of the virtual memory warnings (studio/memory.py; no GPU, no real tools).

    .venv\\Scripts\\python.exe tools\\check_memory.py

What Windows says is free, the programs that use it, how much the engines are thought to
take, the question before a start and the note on a failed task. Reserves 1 GB for a moment
(it is never touched, so no RAM is used). Prints OK / NG per check; exit code 1 if any failed.
"""

from __future__ import annotations

import ctypes
import shutil
import sys
import threading
import time

from checklib import ROOT, check, finish, output_as, scratch

TEMP = scratch("studio-check-memory-", task_path=["tasks"])

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from studio import main_window, memory  # noqa: E402
from studio.jobs.checks import memory_shortage  # noqa: E402
from studio.jobs.job import CANCELED, DONE, FAILED, WAITING, Job, TaskEntry  # noqa: E402
from studio.jobs.model import short_error  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.taskkit import encoding  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

CLIP = TEMP / "clip.mkv"
REAL_STATE, REAL_FILES = memory.state, memory.page_files


def reserve(size: int) -> int:
    alloc = ctypes.windll.kernel32.VirtualAlloc
    alloc.restype = ctypes.c_void_p
    alloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
    return alloc(None, size, 0x3000, 4)     # MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE


def release(address: int) -> None:
    free = ctypes.windll.kernel32.VirtualFree
    free.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
    free(address, 0, 0x8000)                # MEM_RELEASE


def pretend(free: float, limit: float = 88.0, files=("D:\\pagefile.sys 8192 8192",)) -> None:
    memory.state = lambda: memory.State(free, limit)
    memory.page_files = lambda: list(files)


def windows_checks() -> None:
    now = memory.state()
    check("state: some of the limit is free", now is not None and 0 < now.free < now.limit,
          str(now))
    own = dict((name, size) for name, _, size in memory.programs(1000))
    name = "python" if "python" in own else "pythonw"
    address = reserve(memory.GB)
    with memory.Watch() as watch:
        time.sleep(0.5)
        more = dict((n, size) for n, _, size in memory.programs(1000))
        release(address)
    check("programs: what this one reserves is counted", address
          and 0.9 < more[name] - own[name] < 1.2, f"{own.get(name)} {more.get(name)}")
    after = memory.state()
    check("watch: the least that was free", watch.lowest is not None
          and watch.lowest.free < after.free - 0.5, f"{watch.lowest} {after}")
    check("watch: ended", not watch._thread.is_alive())
    ranked = memory.programs()
    check("programs: the most first", len(ranked) == 3
          and [r[2] for r in ranked] == sorted((r[2] for r in ranked), reverse=True))
    files = memory.page_files()
    check("page files: as set in Windows", all(isinstance(f, str) for f in files))


def shortage_checks() -> None:
    limit = memory._performance()
    physical = limit.physical * limit.page / memory.GB
    total = limit.commit_limit * limit.page / memory.GB
    pretend(30, total, files=[f"D:\\page file.sys 1024 {int((total - physical) * 1024)}"])
    check("shortage: less free than needed", memory.shortage(39) == (30, total))
    check("shortage: enough, or nothing known to be needed",
          memory.shortage(29) is None and memory.shortage(0) is None)
    pretend(30, total, files=[f"D:\\pagefile.sys 1024 {int((total - physical + 20) * 1024)}"])
    check("shortage: not while the page file can grow enough", memory.shortage(39) is None
          and memory.shortage(60) is not None, str(memory.may_grow()))
    for entry in ("?:\\pagefile.sys", "C:\\pagefile.sys 0 0"):
        pretend(30, total, files=[entry])
        check(f"shortage: not when Windows sizes the page file ({entry})",
              memory.shortage(39) is None and memory.may_grow() is None)


def needed_checks() -> None:
    def needed(task: str, **values) -> float:
        task_type = REGISTRY.get(task)
        return task_type.memory_needed({**task_type.default_values(), **values})

    # FlashVSR+ measured these with AV1 NVENC (its part included), in GiB at 1080p and 4K.
    presets = REGISTRY.get("flashvsr").presets
    off = {f"{size}: {name}": needed("flashvsr", **{**presets.values(f"{size}: {name}"),
                                                    "codec": "av1_nvenc"}) - own
           for name, sizes in {"Quality": (25.0, 39.1), "Balanced": (13.1, 25.1),
                               "Performance": (13.1, 20.2)}.items()
           for size, own in zip(("FHD", "4K"), sizes)}
    check("needed: FlashVSR+: near what each preset takes, never less",
          all(0 <= value < 2 for value in off.values()), str(off))
    check("needed: more for SVT-AV1, less for 1080p", needed("flashvsr", codec="libsvtav1")
          > needed("flashvsr") + 5 and needed("flashvsr", height=1080) < needed("flashvsr") - 10)
    check("needed: every engine at a height, more the larger", all(
        0 < needed(name, height=720) <= needed(name, height=1080) < needed(name, height=2160)
        < needed(name, height=4320) for name in ("flashvsr", "relayvsr", "recavsr", "rtxvsr",
                                         "seedvr", "swiftvr")))
    # Its own check at 1080p and 4K, in GiB without the encoder (seedvr_infer/memory.py).
    seed = {("7b", "int8", "int8"): (21.8, 34.3), ("7b", "fp16-fast", "fp16"): (34.2, 44.8),
            ("7b", "fp16", "bf16"): (36.7, 47.3), ("7b", "bf16", "int8"): (28.3, 38.9),
            ("7b", "int8", "bf16"): (30.3, 44.4), ("7b", "fp16-fast", "int8"): (25.8, 36.3),
            ("3b", "int8", "int8"): (16.9, 28.3), ("3b", "fp16-fast", "fp16"): (24.3, 34.8),
            ("3b", "fp16", "bf16"): (26.8, 37.4)}
    off = {(*key, height): needed("seedvr", height=height, **values)
           - encoding.memory_needed({"codec": "libx264", "height": height}) - own
           for key, sizes in seed.items() for height, own in zip((1080, 2160), sizes)
           for values in (dict(zip(("model", "vae_dtype", "dit_linear"), key)),)}
    check("needed: SeedVR2: with each model and precision as its own check says",
          all(abs(value) < 2 for value in off.values())
          and needed("seedvr", size="factor", vae_dtype="fp16") == 0, str(off))
    # The same of ReCaVSR (recavsr_infer/runtime/offload.py).
    presets = REGISTRY.get("recavsr").presets
    off = {(name, height): needed("recavsr", **{**presets.values(f"4K: {name}"),
                                                "height": height, "codec": "libx264"})
           - encoding.memory_needed({"codec": "libx264", "height": height}) - own
           for name, sizes in {"Balanced": (16.5, 22.9), "Quality": (25.0, 35.9)}.items()
           for height, own in zip((1080, 2160), sizes)}
    check("needed: ReCaVSR: near what its own check says, never less",
          all(0 <= value < 1 for value in off.values())
          and needed("recavsr", size="factor", dit_linear="bf16") == 0, str(off))
    check("needed: ReCaVSR: the Wan decoder is not INT8, whatever its hidden setting says",
          needed("recavsr", decoder="wan") == needed("recavsr", decoder_precision="bf16")
          > needed("recavsr") + 5)
    # The same of RelayVSR, with the encoder as it counts it (inference.py, plan_wan_offload). Only
    # the large model's linear layers and its shared range matter.
    relay = {("int8", "int8", "tile"): {"libx264": (13.3, 20.1), "av1_nvenc": (14.1, 22.4),
                                        "libsvtav1": (16.7, 32.5)},
             ("int8", "int8", "full"): {"libx265": (15.5, 27.3), "hevc_nvenc": (16.3, 29.4),
                                        "libsvtav1": (19.0, 39.8)},
             ("bf16", "bf16", "full"): {"ffv1": (20.9, 31.9), "av1_nvenc": (21.7, 34.0),
                                        "libsvtav1": (24.4, 44.4)}}
    names = ("wan_linear", "wan_attention", "wan_attention_range")
    off = {(*key, codec, height): needed("relayvsr", height=height, codec=codec,
                                         **dict(zip(names, key))) - own
           for key, codecs in relay.items() for codec, sizes in codecs.items()
           for height, own in zip((1080, 2160), sizes)}
    check("needed: RelayVSR: what its own check says with each encoder, never less",
          all(0 <= value < 1.5 for value in off.values()), str(off))
    check("needed: RelayVSR: a shared range that is hidden does not count",
          needed("relayvsr", wan_linear="bf16") == needed("relayvsr", wan_linear="bf16",
                                                          wan_attention_range="full")
          and needed("relayvsr", wan_attention="bf16")
          == needed("relayvsr", wan_attention_range="full"))
    check("needed: not known when only the input tells the size",
          needed("recavsr", size="factor") == needed("swiftvr", size="factor")
          == needed("relayvsr", size="model") == needed("flashvsr", height=None) == 0)
    check("needed: a size of its own", needed("swiftvr", size="resolution", height=2160) > 20)
    check("needed: other tasks", needed("wait") == needed("ffmpeg") == needed("dgindex") == 0)


def wait(seconds=0, fail_at=0, frames=5) -> TaskEntry:
    return TaskEntry("wait", {"seconds": seconds, "frames": frames, "fail_at": fail_at,
                              "ignore_cancel": False})


def failure_checks() -> None:
    def run(name: str, task: TaskEntry, event=None) -> Job:
        job = output_as(Job(inputs=[str(CLIP)], tasks=[task]), name)
        run_job(job, event or threading.Event(), root=TEMP / "work")
        return job

    pretend(40)
    plain = run("plain", wait(fail_at=2))
    check("failed: with enough free, only the task's error", plain.status == FAILED
          and "irtual memory" not in plain.error + "\n".join(plain.log), plain.error)
    pretend(0.2, 87.9)
    job = run("low", wait(fail_at=2))
    check("failed: at the limit, the error begins with that and keeps the task's",
          job.status == FAILED and job.error.startswith("Possibly out of virtual memory")
          and "0.2 of 87.9 GB" in short_error(job.error) and job.error.endswith(plain.error)
          and job.tasks[0].error == job.error, job.error)
    line = next((line for line in job.log if line.startswith("Virtual memory")), "")
    check("failed: the log names the programs", "0.2 of 87.9 GB" in line
          and line.rstrip().endswith("GB") and line.count(" GB") >= 4, line)
    check("done: nothing about it", run("done", wait()).status == DONE)
    canceled = threading.Event()
    canceled.set()
    stopped = run("canceled", wait(seconds=1), canceled)
    check("canceled: nothing about it", stopped.status == CANCELED
          and "irtual memory" not in stopped.error + "\n".join(stopped.log), stopped.error)
    watch = memory.Watch()
    watch.lowest = memory.State(5.0, 87.9)
    check("failed: numpy's and PyTorch's own errors, not every MemoryError",
          watch.ran_out("X ended with exit code 1: MemoryError: Unable to allocate 574. MiB for "
                        "an array with shape (601624576,) and data type uint8")
          and watch.ran_out("RuntimeError: [enforce fail] DefaultCPUAllocator: not enough memory")
          and not watch.ran_out("MemoryError: 4K does not fit in the GPU's memory"))


def window_checks(app) -> None:
    asked: list[str] = []
    answer = [QMessageBox.StandardButton.No]

    def question(_parent, _title, text, *_args, **_kwargs):
        asked.append(text)
        return answer[0]

    QMessageBox.question = staticmethod(question)
    engine = REGISTRY.get("flashvsr")
    window = main_window.MainWindow()
    runs: list = []
    window.runner.start = lambda only=None: runs.append(only)
    upscale = output_as(Job(inputs=[str(CLIP)], tasks=[
        TaskEntry("flashvsr", engine.default_values())]), "upscale")
    quick = output_as(Job(inputs=[str(CLIP)], tasks=[wait()]), "quick")
    window.model.add([quick, upscale])

    needed = engine.memory_needed(upscale.tasks[0].values)
    pretend(needed - 2, 87.9)
    window._start()
    check("start: asked when less is free than a waiting job takes, No: not started",
          len(asked) == 1 and runs == [] and all(part in asked[0] for part in (
              f"{needed - 2:.0f} GB of 88 GB", f"about {needed:.0f} GB", "FlashVSR+")), str(asked))
    answer[0] = QMessageBox.StandardButton.Yes
    window._start()
    check("start: Yes: started", len(asked) == 2 and runs == [None])
    upscale.skip()
    window._start()
    check("start: not asked for a job that does not run", len(asked) == 2 and len(runs) == 2)
    upscale.requeue()
    upscale.tasks[0].off = True
    check("start: nor for a task that is off", memory_shortage([upscale]) is None)
    upscale.tasks[0].off = False
    upscale.status = FAILED
    answer[0] = QMessageBox.StandardButton.No
    window._reselect([upscale])
    app.processEvents()
    window._start_selected()
    check("start: the selected jobs only: asked, No: left as they were",
          len(asked) == 3 and len(runs) == 2 and upscale.status == FAILED, str(asked[2:]))
    pretend(60, 119.9)
    upscale.status = WAITING
    window._start()
    check("start: enough free: not asked", len(asked) == 3 and len(runs) == 3)

    window._job_started(upscale)
    before = window.global_log.toPlainText()
    pretend(20, 87.9)
    window._job_started(upscale)
    added = window.global_log.toPlainText()[len(before):]
    check("log: a job that starts with too little free",
          "irtual memory" not in before and "20 of 88 GB" in added, added)
    window.close()


def main() -> int:
    app = QApplication.instance() or QApplication([])
    shutil.copytree(ROOT / "tools" / "test_tasks" / "wait", TEMP / "tasks" / "wait")
    REGISTRY.load(task_directories())
    CLIP.write_bytes(b"video")
    windows_checks()
    shortage_checks()
    needed_checks()
    failure_checks()
    window_checks(app)
    memory.state, memory.page_files = REAL_STATE, REAL_FILES
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
