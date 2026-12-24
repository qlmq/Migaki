"""The AviSynth task (AvsBatch, inside the app), with the DGIndex task
(``dgindex.py``) and the encode task (``encode.py``) of the same folder.

``core/`` and ``gui/`` come from AvsBatch, an earlier app of the same author
(copied 2026-12-19, with relative imports). The AviSynth task's
values are the settings an AvsBatch job holds for its script (template, crop
offsets, trim, parameters, its own script, chapters); the app gives the inputs.
``run`` writes the script as the task's output (``.avs``): the next task, the
encode, reads it. A template with ``# @input: d2v`` reads the DGIndex task's
project (the task before it) and the WAVs next to it, which stay in the job's
working folder until the job is done, so the script cannot be a job's last
output (``intermediate``). The preview runs the DGIndex task first when its
output is not there yet (the app's ``can_preview``).

Files: settings, presets and templates in ``data/tasks/avisynth/`` (no template is
built in: core/templates.py), tool paths in Preferences > Tools.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import fields
from pathlib import Path

from studio.taskkit import engine
from studio.taskkit.base import Canceled, RunContext, TaskError, TaskType

from .bridge import FFMPEG, cancel_bridge, task_callbacks
from .core import avs, chapters
from .core.encoder import (
    build_source, file_chapters, job_template, prepare, read_script, template_text,
)
from .core.errors import Canceled as AvsCanceled
from .core.errors import JobError
from .core.job import Job, read_tags
from .core.settings import Settings
from .core.templates import TemplateStore
from .dgindex import PARAMETERS as DGINDEX_PARAMETERS
from .dgindex import STAGES as DGINDEX_STAGES
from .dgindex import DGIndexTask
from .encode import PARAMETERS as ENCODE_PARAMETERS
from .encode import EncodeTask

WORK_NAME = "avisynth"   # the AvsBatch job's folder inside the app's job folder
# The AvsBatch job fields a task's values hold, with their types.
VALUE_TYPES = {"template": str, "crop_offset": list, "trim_start": int, "file_chapters": bool,
               "params": str, "script": str}
# The stage names the core reports (shown through the folder's translation).
STAGES = ("Opening script", "Opening input", "Analyzing audio", "Encoding the video") + DGINDEX_STAGES


def make_job(values: dict, inputs: list[str], job_id: str = WORK_NAME) -> Job:
    job = Job(inputs=[str(p) for p in inputs], id=job_id)
    for key in VALUE_TYPES:
        if key in values:
            setattr(job, key, list(values[key]) if key == "crop_offset" else values[key])
    return job


def job_values(job: Job) -> dict:
    return {key: list(getattr(job, key)) if key == "crop_offset" else getattr(job, key)
            for key in VALUE_TYPES}


def translatable_strings() -> set[str]:
    """The texts held as data: the stage names, the DGIndex and FFmpeg tasks' settings, the
    titles of the settings pages in Preferences and the constants of the copied AvsBatch screens
    (gui/, translated where shown). (The messages of core/ are in English.)"""
    from .core.completion import DIRECTIVES, EXAMPLES, VARIABLES
    from .gui import code_editor, job_panel, preview, template_editor, widgets
    from .settings import PAGES as SETTINGS_PAGES

    found = set(STAGES)
    for _, title, description in SETTINGS_PAGES:
        found.update((title, description))
    found |= engine.parameter_strings(ENCODE_PARAMETERS, ())    # (the shared ones: the app's)
    for parameter in DGINDEX_PARAMETERS:
        found.update((parameter.label, parameter.description, parameter.placeholder))
        found.update(choice.label for choice in parameter.choices)
    found.update((job_panel.FOLD_TIP, *job_panel.CROP_NAMES, preview.INDEXING,
                  template_editor.HELP_AVS, *code_editor.COLOR_LABELS.values(),
                  *code_editor.TRANSLATED_THEMES, *widgets.BACKGROUNDS.values(), *VARIABLES.values(),
                  *DIRECTIVES.values(), *EXAMPLES.values()))
    return found - {""}


class AvisynthTask(TaskType):
    label = "AviSynth"
    category = "Video processing"
    description = ("Makes an AviSynth script from a template (for DVD sources, after the "
                   "DGIndex task); an encode task after it encodes the script")
    multiple_inputs = True   # the template's input_path_1, input_path_2, ...
    intermediate = True      # the script names files in the job's working folder
    required_tools = (
        "ffprobe",
        FFMPEG,
    )

    # -- values -----------------------------------------------------------------
    def default_values(self) -> dict:
        """New tasks: the template chosen last (as AvsBatch's new jobs)."""
        settings = Settings.load()
        store = TemplateStore.current()
        job = Job(inputs=[])
        job.template = store.find(settings.default_template) or next(iter(store.names()), "")
        job.file_chapters = settings.file_chapters
        return job_values(job)

    def new_job_values(self, values: dict, inputs: list[str]) -> dict:
        """The crop offsets and the trim are the file's, as in AvsBatch's new_job: from
        the name's {crop@l,r,t,b} and {trim@n} tags, else none (not the previous
        job's or the workflow's)."""
        crop, trim = read_tags(Path(inputs[0]).stem) if inputs else (None, None)
        return {**values, "crop_offset": list(crop or [0, 0, 0, 0]), "trim_start": trim or 0}

    def saved_problems(self, values: dict) -> list[str]:
        found = [f"unknown setting {key}" for key in values if key not in VALUE_TYPES]
        for key, kind in VALUE_TYPES.items():
            if key in values and (not isinstance(values[key], kind)
                                  or (kind is int and isinstance(values[key], bool))):
                found.append(f"{key}: not {kind.__name__}")
        offset = values.get("crop_offset", [0, 0, 0, 0])
        if not (isinstance(offset, list) and len(offset) == 4
                and all(isinstance(v, int) and not isinstance(v, bool) for v in offset)):
            found.append("crop_offset: not 4 numbers")
        return found

    def problems(self, values: dict) -> list[str]:
        if values.get("script", "").strip():
            return []           # (its own: a template is not needed)
        template = values.get("template", "")
        if not template:
            return [self.tr("There is no script: choose a template, or write the script in the "
                            "task's settings")]
        if TemplateStore.current().find(template) is None:
            return [self.tr("Template not found: {name}").format(name=template)]
        return []

    def input_problems(self, values: dict, previous, inputs: list[str],
                       suffix: str = "") -> list[str]:
        """A template with ``# @input: d2v, ...`` reads only files with those extensions
        (the previous task's output, or the job's files); one without reads any."""
        try:
            template = job_template(make_job(values, []))
        except JobError:
            return []   # problems() says so
        allowed = template.inputs
        if not allowed or (previous is not None and not suffix):
            return []   # (any input; or the previous task's extension is unknown)
        given = {suffix.lower()} if previous is not None else {
            Path(p).suffix.lower() for p in inputs}
        wrong = sorted(s for s in given if s not in allowed)
        if not wrong:
            return []
        arguments = dict(name=template.name, allowed=", ".join(allowed),
                         given=", ".join(s or self.tr("(no extension)") for s in wrong))
        if ".d2v" in allowed:
            return [self.tr("Template {name} reads only {allowed} files (# @input), not "
                            "{given}: put the DGIndex task before this one").format(**arguments)]
        return [self.tr("Template {name} reads only {allowed} files (# @input), not {given}")
                .format(**arguments)]

    def summary(self, values: dict) -> str:
        name = values.get("template") or ""
        name = TemplateStore.current().find(name) or name       # (it may have been renamed)
        if not values.get("script"):
            return name
        return f"{name}*" if name else self.tr("own script")

    def fingerprint(self, values: dict) -> str:
        """The values, and what they name: the template's script and the plugin folders
        (editing those changes the output)."""
        settings = Settings.load()
        text = json.dumps({
            "values": values,
            "template": "" if values.get("script") else template_text(values.get("template", "")),
            "autoload": settings.autoload_dirs,
        }, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    def output_extension(self, values: dict, input_suffix: str) -> str:
        return ".avs"

    def names_work_folder(self, values: dict) -> bool:
        try:
            script = job_template(make_job(values, [])).text
        except JobError:
            return False   # problems() says so
        return avs.uses_variable(script, "work_dir")

    def create_editor(self, parent):
        from .editor import AvisynthEditor

        return AvisynthEditor(self, parent)

    def create_settings(self, parent):
        from .settings import AvisynthSettings

        return AvisynthSettings()

    # -- running ------------------------------------------------------------------
    def run(self, context: RunContext) -> None:
        settings = Settings.load()
        settings.work_dir = str(context.work_dir)   # the script and its parts: <work>\avisynth
        job = make_job(context.values, [str(p) for p in context.inputs])
        with cancel_bridge(context) as token:
            callbacks = task_callbacks(context, self.tr)
            log = callbacks.log
            try:
                prepared = prepare(job, settings)
                log("info", f"Template: {prepared.template.name}")
                source = build_source(job, prepared, settings, token, callbacks)
                info = source.info
                log("info", f"Script output: {info.describe()}")
                text = read_script(source.path).rstrip("\n") + "\n"
                # The source files: the DGIndex project's, else the inputs.
                d2v = prepared.variables.get("d2v_path")
                files = len(chapters.d2v_file_starts(Path(d2v)) or []) if d2v else len(job.inputs)
                if job.file_chapters and files > 1:
                    # For the encode: chapters at the input files' starts, in seconds.
                    times = file_chapters(job, settings, prepared, source, token)
                    text += "# @chapters: " + ", ".join(f"{t:.3f}" for t in times) + "\n"
                    log("info", f"Chapters at the input files' starts: {len(times)}")
                avs.write_script(Path(context.output), text)
            except AvsCanceled:
                raise Canceled() from None
            except JobError as error:
                if context.canceled.is_set():
                    raise Canceled() from None
                raise TaskError(str(error)) from None


assert set(VALUE_TYPES) <= {f.name for f in fields(Job)}
TASK_TYPE = AvisynthTask
MORE_TASK_TYPES = {"dgindex": DGIndexTask, "ffmpeg": EncodeTask}
