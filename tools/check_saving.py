"""Checks of saving the tasks' files, the job's output among them (studio/jobs/saving.py,
plan.py, runner.py, checks.py, store.py and the settings tab's Output page), with the test
task ``wait`` (it copies its input). No GPU.

    .venv\\Scripts\\python.exe tools\\check_saving.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checklib import ROOT, check, finish, output_as, scratch  # noqa: E402

TEMP = scratch("studio-check-saving-", ["tasks"])
sys.path.insert(0, str(ROOT))

from studio.jobs.checks import job_problems, saving_problems  # noqa: E402
from studio.jobs.job import DONE, FAILED, RUNNING, SKIPPED, Job, TaskEntry  # noqa: E402
from studio.jobs.plan import output_state, plan_tasks, planned_output, saved_states  # noqa: E402
from studio.jobs.runner import run_job  # noqa: E402
from studio.jobs.saving import (  # noqa: E402
    ANY, CHANGED, FOLDER, INPUT_FOLDER, NEW, NUMBER, NUMBERED, OTHER_INPUTS, OUTPUT_FOLDER,
    RECORDS, REDO, REPLACE, REPLACED, REUSE, SAME, UNKNOWN, UNNEEDED, Saving, edited, hand_over,
    saving_of, way_of,
)
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402

WORK = TEMP / "work"


def wait(seconds=0, frames=3, fail_at=0, **saving) -> TaskEntry:
    return TaskEntry("wait", {"seconds": seconds, "frames": frames, "fail_at": fail_at,
                              "ignore_cancel": False}, saving=Saving(**saving).to_dict())


def run(job: Job) -> Job:
    job.requeue()
    run_job(job, threading.Event(), root=WORK)
    return job


def reused(job: Job) -> list[str]:
    return [line for line in job.log if line.startswith("Reusing ")]


def setup() -> Path:
    tasks = TEMP / "tasks"
    tasks.mkdir()
    shutil.copytree(ROOT / "tools" / "test_tasks" / "wait", tasks / "wait")
    REGISTRY.load(task_directories())
    clip = TEMP / "in" / "clip.mkv"
    clip.parent.mkdir()
    clip.write_bytes(b"video" * 100)
    return clip


def basic_checks(clip: Path) -> None:
    saved = clip.parent / "clip-wait.mkv"
    job = output_as(Job(inputs=[str(clip)], tasks=[wait(place=INPUT_FOLDER, name="{name}-wait"),
                                         wait(seconds=0.1)]), "out-a")
    plans = plan_tasks(job, WORK)
    check("plan: the saved task's file in the input's folder, as it is named",
          plans[0].output == saved and plans[0].saving is not None and plans[1].saving is None,
          str(plans[0].output))
    check("before: a new file", saved_states(job, WORK) == {0: NEW} and job_problems(job) == [],
          f"{saved_states(job, WORK)} {job_problems(job)}")
    run(job)
    check("run: done, the file saved and recorded", job.status == DONE and saved.is_file()
          and RECORDS.get(saved) is not None and saved_states(job, WORK) == {0: REUSE},
          f"{job.error} {saved_states(job, WORK)}")
    check("run: the working folder removed, the saved file kept",
          not (WORK / job.id).exists() and saved.is_file())
    # The same inputs in a new job (the working folder is gone): the saved file is used.
    other = output_as(Job(inputs=[str(clip)], tasks=[wait(place=INPUT_FOLDER, name="{name}-wait"),
                                           wait(seconds=0.2)]), "out-b")
    stamp = saved.stat().st_mtime_ns
    run(other)
    check("another job, same inputs and settings: the saved file is used",
          other.status == DONE and reused(other) == [f"Reusing {saved} (saved)"]
          and saved.stat().st_mtime_ns == stamp and other.tasks[0].status == DONE,
          str(other.log[-8:]))
    # The usual case: only the last task differs, and the one before the saved one is not
    # saved (its file is gone with the first job's working folder).
    def three(last: float, **saving) -> Job:
        return output_as(Job(inputs=[str(clip)], tasks=[
            wait(frames=5), wait(frames=6, place=INPUT_FOLDER, name="{name}_mid", **saving),
            wait(seconds=last)]), f"out-{last}")
    middle = clip.parent / "clip_mid.mkv"
    run(three(0.01))
    stamp_mid = middle.stat().st_mtime_ns
    again = three(0.02)
    check("a saved file after a task not saved: used, the task before it does not run",
          saved_states(again, WORK) == {0: UNNEEDED, 1: REUSE}, str(saved_states(again, WORK)))
    run(again)
    check("run: only the last task ran", again.status == DONE
          and [t.status for t in again.tasks] == [SKIPPED, DONE, DONE]
          and [t.started is not None for t in again.tasks] == [False, False, True]
          and "Not run: a later task's saved file is used" in again.log
          and reused(again) == [f"Reusing {middle} (saved)"]
          and middle.stat().st_mtime_ns == stamp_mid, "\n".join(again.log))
    # The first task's settings differ: the saved file is not one of these settings.
    again = three(0.02)
    again.tasks[0].values["frames"] = 7
    check("other settings before it: made again, the task before it runs",
          saved_states(again, WORK) == {1: REDO}, str(saved_states(again, WORK)))
    # ... but used all the same when the task says so; what comes after counts as made
    # from that file, not as made with these settings.
    again.tasks[1].saving = Saving(place=INPUT_FOLDER, name="{name}_mid", existing=ANY).to_dict()
    again.tasks[2].saving = Saving(place=INPUT_FOLDER, name="{name}_end").to_dict()
    run(again)
    check("other settings, the file used as it is: the task before it does not run",
          again.status == DONE and middle.stat().st_mtime_ns == stamp_mid
          and again.tasks[0].status == SKIPPED, str(again.log[-8:]))
    honest = three(0.02)
    honest.tasks[2].saving = dict(again.tasks[2].saving)
    check("made from the file as it is: the same as made with that file's settings",
          saved_states(honest, WORK) == {0: UNNEEDED, 1: REUSE, 2: REUSE},
          str(saved_states(honest, WORK)))
    honest.tasks[0].values["frames"] = 7
    check("and not taken for one made with the settings the job had",
          saved_states(honest, WORK) == {1: REDO, 2: REDO}, str(saved_states(honest, WORK)))
    # Other settings: made again (replaced).
    other.tasks[0].values["frames"] = 4
    check("other settings: made again", saved_states(other, WORK) == {0: REDO}
          and job_problems(other) == [])
    time.sleep(0.01)
    run(other)
    check("other settings: run, the file replaced", other.status == DONE and not reused(other)
          and saved.stat().st_mtime_ns != stamp and saved_states(other, WORK) == {0: REUSE})
    # The first job's settings are other now: it makes it again (same inputs: allowed).
    check("back to the first settings: made again", saved_states(job, WORK) == {0: REDO})
    # Any file there: used.
    any_job = output_as(Job(inputs=[str(clip)], tasks=[wait(place=INPUT_FOLDER, name="{name}-wait",
                                                  existing=ANY, frames=9), wait()]), "out-c")
    check("a file there, used whatever it is", saved_states(any_job, WORK) == {0: REUSE})


def blocked_checks(clip: Path) -> None:
    # A file the app did not make: left alone, the job does not start.
    foreign = clip.parent / "clip-mine.mkv"
    foreign.write_bytes(b"the user's")
    job = output_as(Job(inputs=[str(clip)], tasks=[wait(place=INPUT_FOLDER, name="{name}-mine"), wait()]),
                    "out-d")
    problems = job_problems(job)
    check("a file not made by the app: a problem, said before it starts",
          saved_states(job, WORK) == {0: UNKNOWN} and len(problems) == 1
          and str(foreign) in problems[0], str(problems))
    run(job)
    check("a file not made by the app: not started, not replaced",
          job.status == FAILED and foreign.read_bytes() == b"the user's", job.error)
    job.tasks[0].saving = Saving(place=INPUT_FOLDER, name="{name}-mine", existing=ANY).to_dict()
    run(job)
    check("a file not made by the app, any file used: used", job.status == DONE
          and reused(job) == [f"Reusing {foreign} (saved)"] and foreign.read_bytes() == b"the user's")
    # Changed after the app made it.
    saved = clip.parent / "clip-wait.mkv"
    with open(saved, "ab") as file:
        file.write(b"edited")
    job = output_as(Job(inputs=[str(clip)], tasks=[wait(place=INPUT_FOLDER, name="{name}-wait"), wait()]),
                    "out-e")
    check("changed after the app made it: a problem", saved_states(job, WORK) == {0: CHANGED}
          and job_problems(job) != [], str(job_problems(job)))
    # A later task's file made from it: with the changed one, not valid any more either.
    late = output_as(Job(inputs=[str(clip)], tasks=[
        wait(place=INPUT_FOLDER, name="{name}-wait"),
        wait(place=INPUT_FOLDER, name="{name}-late"), wait()]), "out-late")
    (clip.parent / "clip-wait.mkv").unlink()
    run(late)
    later = clip.parent / "clip-wait-late.mkv"
    check("two saved: made", late.status == DONE and later.is_file()
          and saved_states(late, WORK) == {0: REUSE, 1: REUSE}, late.error)
    with open(saved, "ab") as file:
        file.write(b"edited")
    check("the first one changed by hand: the later one is not used, the job stops",
          saved_states(late, WORK) == {0: CHANGED, 1: REDO} and job_problems(late) != [],
          str(saved_states(late, WORK)))
    late.tasks[0].saving = Saving(place=INPUT_FOLDER, name="{name}-wait", existing=ANY).to_dict()
    check("the changed one used as it is: the later one is made from it",
          saved_states(late, WORK) == {0: REUSE, 1: REDO} and job_problems(late) == [],
          str(saved_states(late, WORK)))
    run(late)
    check("then both are used", late.status == DONE and saved_states(late, WORK)
          == {0: REUSE, 1: REUSE}, str(saved_states(late, WORK)))
    # A file the app did not make at a task's name that does not run: left alone, no problem.
    late.tasks[0].saving = Saving(place=INPUT_FOLDER, name="{name}-wait", keep=False).to_dict()
    saved.write_bytes(b"the user's")
    RECORDS.remove(saved)
    late.tasks[1].saving = Saving(place=INPUT_FOLDER, name="{name}-late", existing=ANY).to_dict()
    check("not needed: a file that is not the app's there is no problem",
          saved_states(late, WORK) == {0: UNNEEDED, 1: REUSE} and job_problems(late) == [],
          f"{saved_states(late, WORK)} {job_problems(late)}")
    run(late)
    check("nor is it removed (keep off)", late.status == DONE
          and saved.read_bytes() == b"the user's", late.error)
    late.tasks[0].saving = Saving(place=INPUT_FOLDER, name="{name}-wait", keep=False,
                                  existing=ANY).to_dict()
    run(late)
    check("nor when the job used it", late.status == DONE and reused(late)[0].startswith(
        f"Reusing {saved}") and saved.read_bytes() == b"the user's", str(late.log))
    later.unlink()
    RECORDS.remove(later)
    saved.unlink()
    # Made from other inputs (another file with the same name, saved to one folder).
    shared = TEMP / "shared"
    shared.mkdir()
    a_input = TEMP / "a" / "same.mkv"
    b_input = TEMP / "b" / "same.mkv"
    for path, data in ((a_input, b"a" * 50), (b_input, b"b" * 60)):
        path.parent.mkdir()
        path.write_bytes(data)
    a = Job(inputs=[str(a_input)], tasks=[wait(place=FOLDER, folder=str(shared)), wait()])
    run(a)
    b = Job(inputs=[str(b_input)], tasks=[wait(place=FOLDER, folder=str(shared)), wait()])
    check("made from other inputs: a problem, not replaced",
          a.status == DONE and saved_states(b, WORK) == {0: OTHER_INPUTS}
          and job_problems(b) != [], f"{a.error} {saved_states(b, WORK)}")


def keep_and_chain_checks(clip: Path) -> None:
    # Not kept: removed when the job succeeds (with its record).
    job = output_as(Job(inputs=[str(clip)], tasks=[wait(place=INPUT_FOLDER, name="{name}-gone", keep=False),
                                         wait()]), "out-f")
    gone = clip.parent / "clip-gone.mkv"
    run(job)
    check("not kept: removed when the job is done, said in the log",
          job.status == DONE and not gone.exists() and RECORDS.get(gone) is None
          and any(line.startswith(f"Removed {gone}") for line in job.log), str(job.log[-6:]))
    # Not kept, the job fails after it: kept to continue from it.
    job = output_as(Job(inputs=[str(clip)], tasks=[wait(place=INPUT_FOLDER, name="{name}-gone", keep=False),
                                         wait(fail_at=2)]), "out-g")
    run(job)
    check("not kept, the job failed: kept", job.status == FAILED and gone.is_file())
    job.tasks[1].values["fail_at"] = 0
    run(job)
    check("then requeued: used, and removed when done", job.status == DONE
          and reused(job) == [f"Reusing {gone} (saved)"] and not gone.exists())
    # A chain of saved tasks: a change early makes the later ones again too.
    folder = TEMP / "chain"
    job = Job(inputs=[str(clip)], tasks=[wait(place=FOLDER, folder=str(folder)),
                                         wait(place=FOLDER, folder=str(folder), name="{name}_b"),
                                         wait(place=FOLDER, folder=str(folder), name="{name}-end")])
    plans = plan_tasks(job, WORK)
    check("names made from the first task on; {name} alone changes nothing; the last one is "
          "the output", [p.output.name for p in plans]
          == ["clip.mkv", "clip_b.mkv", "clip_b-end.mkv"]
          and planned_output(job) == str(folder / "clip_b-end.mkv"),
          str([p.output.name for p in plans]))
    job.tasks[0].saving = Saving(place=FOLDER, folder=str(folder), name="{name}-wait").to_dict()
    check("a name on the first: in every later name", [p.output.name for p in plan_tasks(
        job, WORK)] == ["clip-wait.mkv", "clip-wait_b.mkv", "clip-wait_b-end.mkv"])
    unsaved = output_as(Job(inputs=[str(clip)], tasks=[wait(name="{name}_a"), wait(name="{name}_b")]),
                        folder=str(folder))
    check("a task not saved names it too: name_a_b",
          Path(planned_output(unsaved)).name == "clip_a_b.mkv", planned_output(unsaved))
    for name, wanted in (("HQ_{name}", "HQ_clip_a.mkv"), ("whole", "whole.mkv"),
                         ("{name}.x.{name}", "clip_a.x.clip_a.mkv"), ("  ", "clip_a.mkv"),
                         ("typed.MKV", "typed.mkv"), ("{name}.mkv", "clip_a.mkv")):
        output_as(unsaved, name)
        check(f"name {name!r}", Path(planned_output(unsaved)).name == wanted,
              planned_output(unsaved))
    end = folder / "clip-wait_b-end.mkv"
    run(job)
    check("a chain: all saved", job.status == DONE
          and saved_states(job, WORK) == {0: REUSE, 1: REUSE, 2: REUSE})
    run(job)
    check("a chain again: nothing runs, the saved output is the job's",
          job.status == DONE and len(reused(job)) == 3
          and job.result_path == str(end), str(job.log[-6:]))
    job.tasks[0].values["frames"] = 5
    check("a change in the first: the later ones are made again",
          saved_states(job, WORK) == {0: REDO, 1: REDO, 2: REDO}, str(saved_states(job, WORK)))
    job.tasks[0].values["frames"] = 3
    (folder / "clip-wait.mkv").unlink()
    check("the first one's file gone: not needed, the later ones are used",
          saved_states(job, WORK) == {0: UNNEEDED, 1: REUSE, 2: REUSE})
    run(job)
    check("then run: nothing made", job.status == DONE and len(reused(job)) == 2
          and not (folder / "clip-wait.mkv").exists())
    (folder / "clip-wait_b-end.mkv").unlink()
    check("the last one's file gone: made from the second one's",
          saved_states(job, WORK) == {0: UNNEEDED, 1: REUSE, 2: NEW})
    run(job)
    check("then run: only it", job.status == DONE and len(reused(job)) == 1 and end.is_file())
    # Failing while making a saved file again: the old one stays, no partial file.
    old = end.stat().st_mtime_ns
    job.tasks[2].values["fail_at"] = 2
    run(job)
    check("failing: the saved file as it was, no partial file next to it",
          job.status == FAILED and end.stat().st_mtime_ns == old
          and not list(folder.glob(".*partial*")), str(list(folder.iterdir())))


def problem_checks(clip: Path) -> None:
    job = Job(inputs=[str(clip)], tasks=[wait(place=FOLDER), wait()])
    check("a folder to save in, not chosen: a problem",
          any("folder" in p for p in saving_problems(job)), str(saving_problems(job)))
    job.tasks[0].saving = Saving(place=FOLDER, folder="relative").to_dict()
    check("a relative folder: a problem", any("full path" in p for p in saving_problems(job)))
    job.tasks[0].saving = Saving(place=INPUT_FOLDER, name="{name}a|b").to_dict()
    check("a name with a character a name cannot have: a problem",
          any("file name" in p for p in saving_problems(job)))
    job.tasks = [wait(place=INPUT_FOLDER, name="{name}-x"), wait(place=INPUT_FOLDER),
                 wait(name="{name}-end")]
    check("two saved at one path (the second keeps the name): a problem",
          any("same file as task 1" in p for p in saving_problems(job)), str(saving_problems(job)))
    job.tasks = [wait(place=INPUT_FOLDER), wait()]
    check("the input's name in its folder (same extension): the input file, a problem, "
          "no other name made up", plan_tasks(job, WORK)[0].output == clip
          and any("input file" in p for p in saving_problems(job)), str(saving_problems(job)))
    job.tasks = [wait(place=INPUT_FOLDER, name="{name}-wait"), wait()]
    output_as(job, path=str(clip.parent / "clip-wait.mkv"))
    check("a saved file at the job's output: a problem",
          any("same file" in p for p in saving_problems(job)), str(saving_problems(job)))
    # AviSynth's script names DGIndex's files: saved only with them.
    dgindex = TaskEntry("dgindex", REGISTRY.get("dgindex").default_values())
    avs = TaskEntry("avisynth", REGISTRY.get("avisynth").default_values(),
                    saving=Saving(place=INPUT_FOLDER, name="{name}-avs").to_dict())
    job = Job(inputs=[str(clip)], tasks=[dgindex, avs, wait(name="{name}-end")])
    check("AviSynth saved, DGIndex not: a problem",
          any("DGIndex" in p for p in saving_problems(job)), str(saving_problems(job)))
    dgindex.saving = Saving(place=INPUT_FOLDER, keep=False, name="{name}-dgi").to_dict()
    check("AviSynth kept, DGIndex not kept: a problem",
          any("keep" in p for p in saving_problems(job)), str(saving_problems(job)))
    dgindex.saving = Saving(place=INPUT_FOLDER, name="{name}-dgi").to_dict()
    check("both saved: fine", saving_problems(job) == [], str(saving_problems(job)))
    # The script names DGIndex's files: used only while those are there, but not needed for
    # the encode's file (the files are made up here; the plans say what makes them).
    encode = TaskEntry("ffmpeg", REGISTRY.get("ffmpeg").default_values(),
                       saving=Saving(place=INPUT_FOLDER, name="{name}-enc").to_dict())
    job = output_as(Job(inputs=[str(clip)], tasks=[dgindex, avs, encode, wait()]), "out-avs")
    plans = plan_tasks(job, WORK)
    for plan in plans[:3]:
        plan.output.write_bytes(b"made")
        RECORDS.put(plan.output, plan.fingerprint, job.inputs)
    check("DGIndex, script and encode there: used",
          saved_states(job, WORK) == {0: REUSE, 1: REUSE, 2: REUSE}, str(saved_states(job, WORK)))
    plans[0].output.unlink()
    check("DGIndex's file gone: the encode's is used, neither of the two before it runs",
          saved_states(job, WORK) == {0: UNNEEDED, 1: UNNEEDED, 2: REUSE},
          str(saved_states(job, WORK)))
    plans[2].output.unlink()
    check("the encode's gone too: DGIndex runs, and the script is made again",
          saved_states(job, WORK) == {0: NEW, 1: REDO, 2: NEW}, str(saved_states(job, WORK)))
    plans[0].output.write_bytes(b"made")
    RECORDS.put(plans[0].output, plans[0].fingerprint, job.inputs)
    dgindex.saving = Saving(place=INPUT_FOLDER, name="{name}-other").to_dict()
    avs.saving = Saving(place=INPUT_FOLDER, name="clip-dgi-avs").to_dict()    # (as it was named)
    check("DGIndex's file under another name: the script, which names it, is made again",
          plan_tasks(job, WORK)[1].output == plans[1].output
          and saved_states(job, WORK) == {0: NEW, 1: REDO, 2: NEW}, str(saved_states(job, WORK)))
    for plan in plans[:2]:
        plan.output.unlink()
        RECORDS.remove(plan.output)
    check("DGIndex: its audio folder goes with its output",
          REGISTRY.get("dgindex").companion_paths(Path("C:/x/a.d2v")) == [Path("C:/x/a")])
    # The last task's name is the job's output's.
    job = Job(inputs=[str(clip)], tasks=[wait(name="{name}-last")])
    check("the last task's name: the output's",
          Path(planned_output(job)).name == "clip-last.mkv", planned_output(job))
    job.tasks[0].saving = {}
    check("the last task keeps the name: not over the input",
          Path(planned_output(job)).name == "clip-out.mkv", planned_output(job))
    job.tasks[0].saving = Saving(place=OUTPUT_FOLDER).to_dict()
    check("saving data: read back, unknown entries refused",
          Saving.of(job.tasks[0].saving).place == OUTPUT_FOLDER and _refused({"nope": 1})
          and _refused({"place": "elsewhere"}) and _refused({"suffix": "_a"}) and _refused({"keep": "yes"}))


def _refused(data: dict) -> bool:
    try:
        Saving.of(data)
    except ValueError:
        return True
    return False


def output_checks(clip: Path) -> None:
    """The job's output with a file at its place: a number, replaced, or used again."""
    folder = TEMP / "outputs"
    first = output_as(Job(inputs=[str(clip)], tasks=[wait(frames=3)]), "{name}-o", folder=folder)
    out, second = folder / "clip-o.mkv", folder / "clip-o (2).mkv"
    saving = saving_of(first.tasks[0])
    plan = plan_tasks(first, WORK)[0]
    check("output: a folder; nothing chosen for a file there: a number",
          saving.existing == NUMBER and plan.output == out and plan.way == NUMBER
          and output_state(plan) == (out, NEW), f"{saving} {plan}")
    run(first)
    check("output: made and recorded, for a later choice", first.status == DONE and out.is_file()
          and RECORDS.get(out) is not None, first.error)
    check("output: a file there now: the next one gets a number, said before it",
          output_state(plan_tasks(first, WORK)[0]) == (second, NUMBERED)
          and saved_states(first, WORK) == {} and job_problems(first) == [])
    run(first)
    check("output: run again: a file beside it", first.result_path == str(second)
          and out.is_file() and second.is_file())
    first.tasks[0].saving = edited(saving, True, existing=SAME).to_dict()
    check("output: used when its settings are the same, also made with a number chosen",
          saved_states(first, WORK) == {0: REUSE}, str(saved_states(first, WORK)))
    run(first)
    check("output: used: nothing made", first.status == DONE and first.result_path == str(out)
          and reused(first) == [f"Reusing {out} (saved)"] and len(list(folder.iterdir())) == 2)
    first.tasks[0].saving = edited(saving, True, existing=REPLACE).to_dict()
    out.write_bytes(b"the user's")
    check("output: replaced whatever it is", output_state(plan_tasks(first, WORK)[0])
          == (out, REPLACED) and job_problems(first) == [], str(job_problems(first)))
    first.tasks[0].values["fail_at"] = 2
    run(first)
    check("output: replaced only when the new one is done", first.status == FAILED
          and out.read_bytes() == b"the user's")
    first.tasks[0].values["fail_at"] = 0
    run(first)
    check("output: then replaced", first.status == DONE and first.result_path == str(out)
          and out.read_bytes() != b"the user's" and len(list(folder.iterdir())) == 2)
    # The output is never an input.
    over = output_as(Job(inputs=[str(clip)], tasks=[wait()]), path=str(clip))
    check("output: not over an input, also when it replaces files",
          any("input file" in p for p in job_problems(over)), str(job_problems(over)))


def edited_checks() -> None:
    """Choices set back leave nothing; who writes the output has its settings."""
    plain = Saving(name="{name}_x")
    for name, changes in (("a folder", {"place": FOLDER, "folder": "C:\\o"}),
                          ("replaced", {"existing": REPLACE}), ("used", {"existing": SAME})):
        there = edited(plain, True, **changes)
        back = edited(edited(there, True, existing=NUMBER), True, place=INPUT_FOLDER)
        check(f"edited: {name}, then the default again: as before", there != plain
              and back == plain and way_of(there, True) == changes.get("existing", NUMBER),
              f"{there} {back}")
    check("edited: a file on the way: as chosen", edited(plain, False, place=OUTPUT_FOLDER)
          == Saving(place=OUTPUT_FOLDER, name="{name}_x")
          and edited(plain, False, existing=REPLACE) == plain
          and way_of(Saving(place=INPUT_FOLDER, existing=REPLACE), False) == SAME)

    def tasks(before: Saving, after: Saving, off: bool = False):
        a, b = wait(), wait()
        a.saving, b.saving, a.off = before.to_dict(), after.to_dict(), off
        hand_over(a, b)
        return saving_of(a), saving_of(b)

    chosen = Saving(place=FOLDER, folder="C:\\o", name="{name}_a", existing=NUMBER)
    moved = Saving(place=FOLDER, folder="C:\\o", name="{name}_b", existing=NUMBER)
    kept = Saving(place=INPUT_FOLDER, name="{name}_b")
    check("handed over: the output's folder goes with the output, the names stay",
          tasks(chosen, Saving(name="{name}_b")) == (Saving(name="{name}_a"), moved))
    check("handed over: not to a task that saves its file itself",
          tasks(chosen, kept) == (Saving(name="{name}_a"), kept))
    check("handed over: a task turned off keeps it then", tasks(chosen, kept, True) == (chosen, kept))
    check("handed over: a file saved to be used again stays",
          tasks(kept, Saving()) == (kept, Saving()))


def old_queue_checks(clip: Path) -> None:
    """A queue saved while the job had the output's folder, name and path (2026-12-23)."""
    from studio.jobs.checks import changed_since_run
    from studio.jobs.store import load_queue, queue_file, save_queue

    def old(folder: str, name: str, path: str, saving: dict, done: bool = False) -> Job:
        job = Job(inputs=[str(clip)], tasks=[wait(name="{name}_a"), wait(**saving)])
        if done:
            job.status, job.ran = DONE, job.settings()
        save_queue([job])
        data = json.loads(queue_file().read_text(encoding="utf-8"))
        for item in [data["jobs"][0]] + ([data["jobs"][0]["ran"]] if done else []):
            item.update(output_dir=folder, output_name=name, output_path=path)
        queue_file().write_text(json.dumps(data), encoding="utf-8")
        loaded = load_queue()
        return loaded[0] if loaded else Job(inputs=[], tasks=[wait()])

    for label, args, saving, wanted in (
            ("nothing", ("", "", ""), {"name": "{name}_b"}, Saving(name="{name}_b")),
            ("a folder", ("C:\\o", "", ""), {"name": "{name}_b"},
             Saving(place=FOLDER, folder="C:\\o", name="{name}_b", existing=NUMBER)),
            ("a name", ("", "[{name}]", ""), {"name": "{name}_b"}, Saving(name="[{name}_b]")),
            ("a path", ("C:\\o", "n", "D:\\p\\q.mp4"), {},
             Saving(place=FOLDER, folder="D:\\p", name="q", existing=REPLACE)),
            ("a folder, the task saved", ("C:\\o", "n", ""),
             {"place": INPUT_FOLDER, "name": "{name}_b"},
             Saving(place=INPUT_FOLDER, name="{name}_b"))):
        job = old(*args, saving)
        check(f"an earlier queue: {label}", saving_of(job.tasks[-1]) == wanted
              and saving_of(job.tasks[0]).name == "{name}_a", str(job.tasks[-1].saving))
    done = old("C:\\o", "", "", {}, done=True)
    check("an earlier queue: a done job did not change", done.ran != {}
          and not changed_since_run(done) and saving_of(done.tasks[-1]).folder == "C:\\o")
    queue_file().unlink()


def panel_checks(clip: Path) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from studio import output_page as module
    from studio.flow_bar import INPUT_PAGE, OUTPUT_PAGE, task_page
    from studio.job_panel import JobPanel
    from studio.jobs.workflows import WorkflowStore

    app = QApplication.instance() or QApplication([])
    job = output_as(Job(inputs=[str(clip)], tasks=[wait(), wait()]), "out-panel")
    panel = JobPanel(WorkflowStore())
    panel.set_jobs([job])
    panel._choose_page(OUTPUT_PAGE)
    page, table = panel.output_page, panel.output_page.table

    def choose(combo, data) -> None:
        combo.setCurrentIndex(combo.findData(data))
        combo.activated.emit(combo.currentIndex())

    def type_in(edit, text: str) -> None:
        edit.setText(text)
        edit.setModified(True)
        page._typed()

    def cells(row: int) -> list[str]:
        return [table.topLevelItem(row).text(column) for column in range(4)]

    def shown(key: str) -> bool:
        return not page.rows[key][1].isHidden()

    def choices(combo) -> list:
        return [combo.itemData(i) for i in range(combo.count())]

    check("table: a row for each task, the output's chosen", table.topLevelItemCount() == 2
          and cells(0) == ["Wait (test)", "(not saved)", "", ""]
          and cells(1) == ["Wait (test) (output)", "out-panel.mkv", "the input's", "makes it"]
          and page.row.index == 1 and table.currentItem() is table.topLevelItem(1),
          f"{cells(0)} {cells(1)}")
    check("the output: always saved, always kept, a number or replaced too",
          choices(page.place) == [INPUT_FOLDER, FOLDER] and not shown("keep")
          and choices(page.existing) == [NUMBER, REPLACE, SAME, ANY]
          and page.existing.currentData() == NUMBER and shown("existing") and not shown("folder"))
    table.setCurrentItem(table.topLevelItem(0))
    check("a click on another task's row: its file's settings", page.row.index == 0
          and choices(page.place) == ["", OUTPUT_FOLDER, INPUT_FOLDER, FOLDER]
          and choices(page.existing) == [SAME, ANY])
    check("not saved: no path, nothing about a file there; the name ({name} later) shown",
          not shown("path") and not shown("keep") and not shown("existing") and shown("name"))
    choose(page.place, INPUT_FOLDER)
    check("a place: the name is {name} as it is at first", page.name.text() == "{name}")
    type_in(page.name, "")
    check("the name cleared: it is {name} again",
          page.name.text() == "{name}" and "name" not in job.tasks[0].saving)
    type_in(page.name, "{name}-wait")
    check("a place chosen saves the task's file there",
          job.tasks[0].saving == {"place": INPUT_FOLDER, "name": "{name}-wait"}
          and page.path.text() == str(clip.parent / "clip-wait.mkv") and shown("keep")
          and cells(0) == ["Wait (test)", "clip-wait.mkv", "the input's", "makes it"],
          f"{job.tasks[0].saving} {page.path.text()} {cells(0)}")
    marks = [chip.mark for chip in panel.bar.buttons()]
    check("strip: a dot on the saved task (a new file: info)", marks == ["", "info", "", ""],
          str(marks))
    # The note is in the tabs' row, which every task has: the page stays put.
    panel.resize(640, 700)
    panel.show()                   # (hidden, nothing is laid out)
    places = []
    for task in (0, 1):            # (saved, not saved)
        panel._choose_page(task_page(task))
        app.processEvents()
        places.append((panel.tabs.geometry(), panel.editor_holder.geometry(), panel.tabs.note))
    check("the settings stay in place from task to task, saved or not",
          places[0][:2] == places[1][:2], str(places))
    check("beside the tabs: what the next run does, of the saved task only",
          places[0][2] != "" and places[1][2] == "", str([note for *_, note in places]))
    panel._choose_page(task_page(0))
    app.processEvents()
    room = panel.tabs.note_room()
    QTest.mouseClick(panel.tabs, Qt.MouseButton.LeftButton,
                     pos=QPoint(room.left() + 2, room.center().y()))
    beside = panel.page
    QTest.mouseClick(panel.tabs, Qt.MouseButton.LeftButton,
                     pos=QPoint(room.right() - 10, room.center().y()))
    check("a click on the note (not beside it): its file's settings", beside == task_page(0)
          and panel.page == OUTPUT_PAGE and page.row.index == 0, f"{beside} {panel.page}")
    panel._choose_page(INPUT_PAGE)
    panel._choose_page(OUTPUT_PAGE)
    check("the row chosen stays chosen", page.row.index == 0)
    # The fields and the table stay in place from row to row.
    app.processEvents()
    lefts = set()
    for row in (0, 1):
        table.setCurrentItem(table.topLevelItem(row))
        app.processEvents()
        lefts.add((page.name.x(), page.name.width(), table.height()))
    check("the fields stay in place from row to row", len(lefts) == 1, str(lefts))
    # The output: a folder, then a file there.
    page.row = None
    panel.show_file(1)
    choose(page.place, FOLDER)
    check("a folder, none given yet: no path, a problem said", shown("folder") and not shown("path")
          and "folder" in panel.tasks_note.text() and cells(1)[3] == "", panel.tasks_note.text())
    folder = TEMP / "panel"
    folder.mkdir()
    type_in(page.folder, str(folder))
    check("the folder typed: the path", page.path.text() == str(folder / "out-panel.mkv")
          and cells(1)[2] == str(folder) and planned_output(job) == page.path.text(), str(cells(1)))
    (folder / "out-panel.mkv").write_bytes(b"there")
    panel.refresh()
    check("a file there: the number it gets", page.path.text() == str(folder / "out-panel (2).mkv")
          and cells(1)[1] == "out-panel (2).mkv" and cells(1)[3] == module.next_text(NUMBERED)
          and page.state.text() == module.state_note(NUMBERED), f"{cells(1)} {page.state.text()}")
    choose(page.existing, REPLACE)
    check("replaced: said", page.path.text() == str(folder / "out-panel.mkv")
          and page.state.text() == module.state_note(REPLACED) and panel.tasks_note.isHidden())
    choose(page.existing, SAME)
    check("used if the settings are the same: not made by the app, a problem",
          cells(1)[3] == "cannot start" and not panel.tasks_note.isHidden(), str(cells(1)))
    choose(page.existing, NUMBER)
    choose(page.place, INPUT_FOLDER)
    check("all of it set back: nothing left but the name",
          job.tasks[1].saving == {"name": "out-panel"}, str(job.tasks[1].saving))
    # Another task writes the output: its folder goes along, the names stay.
    choose(page.place, FOLDER)
    type_in(page.folder, str(folder))
    panel._add_task(REGISTRY.get("wait"), 2)
    check("a task added after it: the output's folder is the new one's",
          saving_of(job.tasks[2]) == Saving(place=FOLDER, folder=str(folder), existing=NUMBER)
          and job.tasks[1].saving == {"name": "out-panel"},
          f"{job.tasks[1].saving} {job.tasks[2].saving}")
    panel._turn_task(2, True)
    check("it is turned off: the one before it has the folder",
          saving_of(job.tasks[1]).folder == str(folder) and job.tasks[2].saving == {})
    panel._turn_task(2, False)
    panel._remove_task(2)
    check("turned on and removed: the one before it has it again",
          saving_of(job.tasks[1]).folder == str(folder) and len(job.tasks) == 2)
    panel._choose_page(OUTPUT_PAGE)
    panel.file_task = job.tasks[0].id
    other = Job(inputs=list(job.inputs), tasks=[t.copy_settings() for t in job.tasks])
    panel.set_jobs([other])
    check("another job with the same tasks: the same row", page.row.index == 0)
    panel.set_jobs([Job(inputs=list(job.inputs), tasks=[])])
    check("no tasks: no table, no settings", page.files.isHidden() and page.section.isHidden())
    # A task that does not run because a later one's file is used: said on its page and strip.
    kept = output_as(Job(inputs=[str(clip)], tasks=[
        wait(frames=8), wait(place=INPUT_FOLDER, name="{name}-kept"), wait()]), "out-kept")
    run(kept)
    waiting = Job(inputs=[str(clip)], tasks=[t.copy_settings() for t in kept.tasks])
    panel.set_jobs([waiting])
    panel._choose_page(task_page(0, 0))
    check("a task not needed: a muted dot and the note",
          [chip.mark for chip in panel.bar.buttons()] == ["", "muted", "success", "", ""]
          and panel.tabs.note == "Not run: a later task's saved file is used",
          f"{[chip.mark for chip in panel.bar.buttons()]} {panel.tabs.note}")
    panel._choose_page(OUTPUT_PAGE)
    check("table: not needed, used, a number for the output",
          [cells(row)[3] for row in range(3)] == [
              "does not run", "uses the one there", "makes one with a number"],
          str([cells(row) for row in range(3)]))
    panel.set_jobs([kept])
    check("a finished job: its tasks not saved have no mark",
          [chip.mark for chip in panel.bar.buttons()] == ["", "", "success", "", ""])
    check("a finished job: the file it made", cells(2)[3] == "made"
          and page.path.text() == kept.result_path, str(cells(2)))
    type_in(page.name, "out-kept-2")
    check("... until its settings are changed", cells(2)[1] == "out-kept-2.mkv"
          and cells(2)[3] == "makes it", str(cells(2)))
    kept.tasks[1].off = True
    panel.refresh()
    check("table: a task that is off", cells(1)[3] == "off"
          and table.topLevelItem(1).font(0).strikeOut())
    kept.tasks[1].off = False
    kept.status = RUNNING
    panel.refresh()
    check("a running job: not to be edited", not page.place.isEnabled() and not page.name.isEnabled())
    named = Job(inputs=[str(clip)], tasks=[wait()])
    panel.set_jobs([named])
    check("the same name as the input: -out", page.path.text().endswith("clip-out.mkv"),
          page.path.text())
    panel.deleteLater()
    app.processEvents()


def main() -> int:
    clip = setup()
    basic_checks(clip)
    blocked_checks(clip)
    keep_and_chain_checks(clip)
    problem_checks(clip)
    output_checks(clip)
    edited_checks()
    old_queue_checks(clip)
    panel_checks(clip)
    os.chdir(ROOT)
    return finish(TEMP)


if __name__ == "__main__":
    sys.exit(main())
