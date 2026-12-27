# Migaki

English | [日本語](docs/README.ja.md)

A video processing queue for Windows (PySide6). A job is one input video and
a list of tasks run in order: DGIndex (for DVD sources), an AviSynth script,
an ffmpeg encode, super-resolution (FlashVSR+, ReCaVSR, RelayVSR, RTX VSR,
SeedVR2 or SwiftVR), or tasks of your own (a command whose progress is read from its
output). Each task runs as its own process; the output of one task is the input of the next,
kept in the job's working folder until the job succeeds.

![The main window: the job list, and a job's tasks and settings](docs/images/main.en.png)

## Start

Needs Windows and [uv](https://docs.astral.sh/uv/) (which gets Python 3.15).

```
uv sync
uv run python -m studio
```

`make-shortcut.bat` creates a shortcut that starts the app without a console
window (and, if you answer y, on the desktop and in the Start menu).

The window is in English or Japanese (Preferences > General > Language, from
the next start), with light and dark color presets (Preferences > Colors).
Preferences > Toolbar chooses the toolbar's items, their order (drag them) and
which show a label; a right click on a button hides it or its label. A double click on the handle beside the
settings, or on the one above the log, folds that part away, and back.

## Tools

Migaki does not include the programs and folders its tasks run (ffmpeg,
ffprobe, DGIndex, the super-resolution engines' folders, and the tools a
command task names). They are listed in Preferences > Tools, with the tasks
that use each. A tool without a path is looked for next to the programs that
are set (ffprobe next to ffmpeg), then in PATH. A job whose tools are not
found does not start, and the Settings tab says which. FFV1 is written into
.mp4, which needs ffmpeg 8.0 or newer; with an older one, choose .mkv as the
file type.

AviSynth scripts also need AviSynth+, an ffmpeg that reads them, and the
plugins they use (Preferences > AviSynth > Plugin folders). None comes with
Migaki: write one in an AviSynth task's settings (Ctrl+Space suggests names) and
save it as a template for other jobs. Preferences > AviSynth > Templates edits
the templates. The `{ }` button above a script lists the variables and
directives it can use, with a few examples. One of them, `work_dir`, is the
job's working folder, for a source filter's index files:
`LWLibavVideoSource(input_path, cachedir=work_dir)`.

## Job list

Each job shows its input, its output and its tasks, with the progress or the
result at the right: "3/7" is the running task's place among the job's tasks,
and the time left is that task's. A waiting job that cannot start says why
(for example an input file or a tool that is not there), and a done job whose
settings were changed afterwards says so: requeue it to run it with them. A
failed job shows the reason, also on the Settings tab with a button for its
log. The tooltip has each task's state. A double click on a done job opens its
output.

Start runs the waiting jobs from the top of the list (drag jobs to change their
order); its menu, or the list's
right-click menu, runs only the selected ones (also those that failed, were
canceled or are skipped). Stop cancels the running job; its menu can stop the
queue when that job is done instead. When the queue has finished while another
program is in front, a Windows notification says how many jobs were done and
failed (Preferences > General turns it off).

The super-resolution engines take a lot of Windows' virtual memory (RAM + page
file): for 4K about 40 GB with SeedVR2 (Quality 50 GB) and 25 GB with FlashVSR+
(Quality 40 GB). When less is free, Start says so first, with the programs that
use the most. A job that failed with almost none left says that this is the
likely reason. Close programs or enlarge the page file.

Ctrl+D (or Duplicate in the right-click menu) adds a copy of the selected jobs,
to run them with other settings as well. The Delete key removes the selected
jobs. It asks first, unless all of them are done and were not changed since.
Both keys work only while the list has the focus.

## Settings tab

At the top, a strip shows the selected job's flow: Input → each task → Output.
Its buttons show that part's settings below; a task's settings are in tabs
(such as Processing and Encoding). Drag a task's button to change the
order; right-click it to add a task after it, move it, remove it or turn it off
(it stays with its settings, struck out, and the job runs without it). ＋ adds a
task after the one shown. Above the strip, the Workflow row shows which saved
workflow the tasks are, or "(changed)" after the name of the one they were
taken from, and applies another (or the same one again, to undo the changes);
its buttons clear the tasks (Input → Output only), save them as a workflow or
manage the saved ones.

![An AviSynth task's settings, in the dark colors](docs/images/avisynth.en.png)

A job can read several files one after another (a folder dropped on the list
makes one job of its video files; the Input page of the settings tab adds,
removes and reorders them). Task types that read one file get the first one.

With several jobs selected, what you change (a setting, or a task added,
removed or moved) is changed in each of them, and the rest stays as each has
it. If their tasks are not the same kinds in the same order, only the output
and the workflow can be set for all; a button gives them the first job's tasks.

## Workflows

A workflow is a saved list of tasks with their settings (for example DGIndex,
the AviSynth script, its encode, then super-resolution). "New jobs" next to Add
chooses the one that files you add or drop get; "Workflow of the last job"
copies the last job's tasks instead. The Workflow row of the settings tab (or
the job list's right-click menu) applies one to the selected jobs, saves the
current tasks as one, or manages them; to build one from nothing, clear a
job's tasks there first. A job kept only to edit a workflow can be skipped
(Skip on the toolbar or in the right-click menu): the queue passes it by until
it is requeued. Saved in `data\workflows.json`.

## The output and saved files

The Output page of the Settings tab lists the file each task makes, where it is
saved and what the next run does with it. Choose a row to set, below the list:

- where to save it. The last task's file is the job's output: in the input's
  folder or another one. The other tasks' files are not saved, unless you choose
  a place (the output's folder, the input's or another): they stay in the
  working folder, which is removed when the job is done
- its file name: `{name}` is the name so far, the input's as the tasks before
  named it. `{name}_4K` adds after it, `HQ_{name}` before it; without `{name}`
  it is the whole name
- what happens if the file exists: for the output, the new one gets a number
  ("name (2)") or replaces it, or the file is used again as the other tasks'
  are.

All of it is saved with the workflow.

![The Output page](docs/images/output.en.png)

A saved file made with the same settings from the same input is used again
by the next run, also by another job, and the tasks before it do not run: you
can continue from the middle, or switch between workflows that differ in one
task. Migaki records the settings of each file it makes (a hash, in
`data\saved_outputs.json`; the files are not changed). With other settings the
file is made again, unless the task is set to use it as it is. To keep the
results of several settings side by side, give them different names. A file
Migaki did not make is not replaced, unless you chose that for the output: the
job does not start, and the Settings tab says why.

A failed or canceled job keeps its working folder: requeued, it continues
after the tasks whose outputs are still valid (same input, same settings).
Removing a job deletes its working folder; Remove > Remove unused working
folders deletes those of jobs no longer in the list.

## Super-resolution

The engines run in their own folders and Python environments. **All but RTX VSR
need these forks**, which have the options Migaki passes (progress as JSON lines,
cancel through standard input, the encoder's settings); the engines as
originally published do not have them.

- FlashVSR+: [qlmq/FlashVSR_Plus](https://github.com/qlmq/FlashVSR_Plus)
- ReCaVSR: [qlmq/ReCaVSR](https://github.com/qlmq/ReCaVSR)
- RelayVSR: [qlmq/RelayVSR](https://github.com/qlmq/RelayVSR)
- SeedVR2: [qlmq/SeedVR](https://github.com/qlmq/SeedVR)
- SwiftVR: [qlmq/SwiftVR](https://github.com/qlmq/SwiftVR)

Clone the ones you want into `engines\<tool>` in Migaki's folder (`flashvsr`,
`recavsr`, `relayvsr`, `seedvr`, `swiftvr`) and install them there as their README
says (the environment and the model weights): they are found without setting a
path. For one elsewhere, set its folder in Preferences > Tools. An engine's
Python is `.venv\Scripts\python.exe` there, or the tool `<engine>_python`. The
docstring of each `studio\tasks\<engine>\main.py` says what it starts.

RTX VSR is NVIDIA's RTX Video Super Resolution, from their `nvidia-vfx` package.
It upscales, or removes noise or blur at the same size, one frame at a time. It
needs an RTX GPU (driver 570.65 or newer). To install it, use *Install...* in the
row `rtxvsr` of Preferences > Tools: it shows what is downloaded (about 2.6 GB)
and the licenses, and makes a Python environment in `engines\rtxvsr`. Migaki does
not include `nvidia-vfx`, which is under NVIDIA's own license: it is downloaded from
NVIDIA to your PC once you have accepted it. To remove it, delete the folder.

The processing presets are each engine's own; the encoding presets (H.264,
HEVC and AV1 on the CPU or NVENC, FFV1) are shared by all of them and the
FFmpeg task. The input's audio tracks and chapters are copied to the output.

![A super-resolution task's encoding settings](docs/images/encoding.en.png)

After an engine's options change, these check the tasks against it (no GPU):

```
.venv\Scripts\python.exe tools\check_engines.py --real engines
<FlashVSR+>\.venv\Scripts\python.exe studio\tasks\flashvsr\check_options.py
```

## Task types

Each task type is a folder in `studio\tasks\`: `main.py` (Python) or
`task.toml` (a command), with `translations\<language>.json` for its texts.
A folder there is private (not in git) unless `.gitignore` lists it as an
exception to `/studio/tasks/*`; to publish one, add a line such as
`!/studio/tasks/my-task/`. The app's log lists the private ones at start-up.

A command task type needs no Python: `task.toml` gives the command line with
placeholders (`{input}`, `{output}`, the parameters, tools such as
`{ffmpeg}`), the parameters (the settings panel is made from them), how to
read progress from the output (a regular expression or JSON lines) and how to
cancel. `studio\taskkit\command.py` describes the format, and
`examples\tasks\hqdn3d\` is an example (ffmpeg's hqdn3d filter).

## Where files go

Everything stays inside the project folder:

- `engines\` the super-resolution engines
- `data\` settings, presets, the queue, workflows, window state (`window.ini`)
- `studio\tasks\<name>\` the task types, built in or your own
- `.env` machine-specific environment variables (optional, not in git)

The exceptions are the job working folders, which hold the files passed
between tasks (`%TEMP%\studio\<job id>` by default; Preferences > General >
Working files > Folder puts them in `<folder>\<job id>` instead), and the
output folders you choose.

## Environment variables

| Variable | Effect |
|---|---|
| `STUDIO_HOME` | Folder that holds `data\` and `engines\` instead of the project folder (for tests) |
| `STUDIO_TASK_PATH` | More folders of task types, separated by `;` (after `studio\tasks\`) |
| `STUDIO_NATIVE_FRAME=1` | Normal Windows title bar (menu and toolbar below it) |
| `STUDIO_MULTI_INSTANCE=1` | Allow more than one window (testing) |

## License

[MIT](LICENSE). The color presets come from other projects, also under the
MIT License: [third-party notices](docs/THIRD_PARTY_NOTICES.md). The programs,
engines and model weights the tasks run are not part of Migaki and have their
own licenses.
