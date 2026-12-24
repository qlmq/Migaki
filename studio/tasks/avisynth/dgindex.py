"""The DGIndex task: indexes DVD video (VOB / MPEG-2) for the AviSynth task.

It runs AvsBatch's built-in preprocessor ``dgindex`` (core/presets.py: DGIndex
with ``-om 2``, then the demuxed audio tracks to WAV with their delay) on all
the job's inputs, joined in order. The output is the DGIndex project
(``.d2v``); the WAVs and the manifest of the script variables go in the folder
next to it, named like it (``01-dgindex\\``, core/prep.py ``files_folder``). A
template with ``# @input: d2v`` reads them (``d2v_path``, ``wav_path``...),
so only the AviSynth task can read the output (``read_by``) and a job cannot
end with it. It is quick and on the CPU, so the AviSynth task's preview runs
it (``can_preview``).

Settings (DGIndexManual.html, the command-line table): the field operation
(-fo), the iDCT algorithm (-ia) and the audio tracks (all: -om 2; some: -om 1
-tn ...). The defaults make AvsBatch's command. Left out: -yr (only for RGB
output from DGDecode), -om 0 / 3 and -drc / -dsd / -dsa (DGIndex's own AC3
decoding: one track only, no LPCM or MP2; ffmpeg converts every demuxed track
to WAV instead, at the same sample as DGIndex's decoding), -rg, the TS PIDs,
-od and -at.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import asdict, replace
from pathlib import Path

from studio.taskkit import params
from studio.taskkit.base import Canceled, RunContext, TaskError, TaskType
from studio.taskkit.params import Choice, Parameter
from studio.tools import Tool

from .bridge import FFMPEG, cancel_bridge, task_callbacks
from .core.errors import Canceled as AvsCanceled
from .core.errors import JobError
from .core.prep import files_folder, run_prep
from .core.presets import BUILTIN_PREP
from .core.settings import Settings

DGINDEX = next(prep for prep in BUILTIN_PREP if prep.name == "dgindex")
STAGES = ("Indexing",)
# The command with the settings; the defaults give DGINDEX's own command.
COMMAND = '"{{dgindex}}" -i {{inputs}} -o "{{work}}\\prep" -ia {idct} -fo {field} -yr 1 {audio} -exit -hide'
_TRACKS = re.compile(r"^[0-9a-f]{1,2}(,[0-9a-f]{1,2})*$")

PARAMETERS = [
    Parameter("field_operation", "choice", "Field operation", "0",
              "How DGIndex treats the pulldown flags of the video. Honor: the frames as "
              "shown (3:2 pulldown film plays at 29.97 fps). Force film: a 3:2 pulldown film "
              "at 23.976 fps (when nearly all of it is film; the audio stays in sync). "
              "Ignore: the frames as stored. (-fo)",
              choices=[Choice("0", "Honor pulldown flags"), Choice("1", "Force film"),
                       Choice("2", "Ignore pulldown flags")]),
    Parameter("idct", "choice", "iDCT algorithm", "4",
              "How the video is decoded (DGDecode reads it from the project). Accuracy: "
              "IEEE-1180 reference, then 64-bit floating point, then the others; SSE2 MMX is "
              "the fastest. (-ia)",
              choices=[Choice("1", "32-bit MMX"), Choice("2", "32-bit SSE MMX"),
                       Choice("3", "32-bit SSE2 MMX"), Choice("4", "64-bit floating point"),
                       Choice("5", "IEEE-1180 reference"), Choice("6", "Skal SSE MMX"),
                       Choice("7", "Simple MMX")]),
    Parameter("audio", "choice", "Audio tracks", "all",
              "The audio tracks made into WAV files for the AviSynth task (wav_path_1, "
              "wav_path_2, ... in this order). (-om 2, or -om 1 -tn)",
              choices=[Choice("all", "All tracks"), Choice("some", "Only these tracks")]),
    Parameter("tracks", "text", "Track IDs", "",
              "The tracks' IDs, in hex, separated by commas: as in the names DGIndex gives "
              "the tracks (T80 = 80). AC3 80-87, DTS 88-8f, LPCM a0-a7, MPEG audio c0-c7.",
              enabled_if={"audio": "some"}, required=True, placeholder="e.g. 80,81"),
]
DEFAULTS = params.defaults(PARAMETERS)


def _tracks(values: dict) -> str:
    return values.get("tracks", "").replace(" ", "").lower()


def command(values: dict) -> str:
    values = {**DEFAULTS, **values}
    audio = f"-om 1 -tn {_tracks(values)}" if values["audio"] == "some" else "-om 2"
    return COMMAND.format(idct=values["idct"], field=values["field_operation"], audio=audio)


def preprocessor(values: dict):
    """AvsBatch's DGIndex preprocessor with the task's settings."""
    return replace(DGINDEX, command=command(values))


class DGIndexTask(TaskType):
    label = "DGIndex"
    category = "Video processing"
    description = ("Indexes DVD video (VOB, MPEG-2) for the AviSynth task's D2VSource and "
                   "converts the audio tracks to WAV with their delay")
    multiple_inputs = True       # one project of all the inputs, in order
    intermediate = True          # the project and the WAVs stay in the job's working folder
    read_by = ("avisynth",)
    can_preview = True
    required_tools = (
        Tool("dgindex", "DGIndex.exe (DGMPGDec): indexes the DVD video"),
        FFMPEG,
        "ffprobe",
    )

    def default_values(self) -> dict:
        return dict(DEFAULTS)

    def problems(self, values: dict) -> list[str]:
        found = params.problems(PARAMETERS, values, self.tr)
        values = {**DEFAULTS, **values}
        if values["audio"] == "some" and _tracks(values) and not _TRACKS.match(_tracks(values)):
            found.append(self.tr("Track IDs: hex numbers separated by commas, e.g. 80,81"))
        return found

    def saved_problems(self, values: dict) -> list[str]:
        return params.saved_problems(PARAMETERS, values)

    def summary(self, values: dict) -> str:
        """What differs from the defaults, e.g. "Force film · tracks 80"."""
        values = {**DEFAULTS, **values}
        parts = []
        for parameter in PARAMETERS[:2]:
            if values[parameter.name] != parameter.default:
                label = next(c.label for c in parameter.choices
                             if c.value == values[parameter.name])
                parts.append(self.tr(label))
        if values["audio"] == "some":
            parts.append(self.tr("tracks {ids}").format(ids=_tracks(values)))
        return " · ".join(parts)

    def create_editor(self, parent):
        # The track IDs only when some tracks are chosen (hidden, as in the other tasks).
        return params.ParameterEditor(PARAMETERS, self.tr, parent, hide=True)

    def fingerprint(self, values: dict) -> str:
        """The command it runs (the inputs are the runner's part); the defaults give
        the fingerprint the task had before it had settings."""
        return hashlib.sha1(repr(asdict(preprocessor(values))).encode("utf-8")).hexdigest()

    def output_extension(self, values: dict, input_suffix: str) -> str:
        return ".d2v"

    def companion_paths(self, output: Path) -> list[Path]:
        return [files_folder(output)]     # the WAVs and the manifest

    def run(self, context: RunContext) -> None:
        folder = files_folder(Path(context.destination or context.output))
        settings = Settings.load()
        context.progress(stage=self.tr("Indexing"))
        with cancel_bridge(context) as token:
            callbacks = task_callbacks(context, self.tr)
            try:
                variables = run_prep(preprocessor(context.values), [str(p) for p in context.inputs],
                                     folder, settings,
                                     token, callbacks.log,
                                     callbacks.fraction)
            except AvsCanceled:
                raise Canceled() from None
            except JobError as error:
                if context.canceled.is_set():
                    raise Canceled() from None
                raise TaskError(str(error)) from None
        context.check_canceled()
        if {**DEFAULTS, **context.values}["audio"] == "some" and not variables.get("wav_count"):
            raise TaskError(self.tr("None of the audio tracks {ids} is in the input (DGIndex "
                                    "names the tracks it finds: T80 = 80)").format(
                                        ids=_tracks(context.values)))
        shutil.copyfile(variables["d2v_path"], context.output)
        context.log(f"Audio tracks: {variables.get('wav_count', 0)}")
