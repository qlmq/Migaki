"""Super-resolution with FlashVSR+ (``inference.run_stream`` in its own venv).

Run as the other engines are (``taskkit.engine.EngineTask``): ``python -u -m
inference.run_stream --progress-json --no-audio <options> --input ... --output
<the task's folder>\\engine<ext>`` in the FlashVSR+ folder, progress from its ``@@progress``
JSON lines (``engine.JsonProgress``), cancel by writing ``cancel`` to its stdin (the process
tree is killed after ``engine.CANCEL_TIMEOUT``), the temporary files it announced removed when
it does not end well, and the input's audio tracks and chapters added by the app
(``engine.add_audio``: all the tracks, where they were relative to the first frame).

Where FlashVSR+ is: the tool ``flashvsr`` (a folder; Preferences > Tools); its Python is
``.venv\\Scripts\\python.exe`` there unless the tool ``flashvsr_python`` names another one.
FlashVSR+ encodes with its own ffmpeg (its .env); the app's ffmpeg adds the audio. Its .env
also sets TEMP, so the app leaves TEMP and torch's compile cache where they are.

The values are every option of options.py, the encoding and audio settings (encode.py, on the
page every upscaler shares) and the names of the processing and encoding presets (``preset`` /
``encode_preset``, not passed to the CLI and not part of the fingerprint). The processing
presets are FlashVSR+'s own (presets.py), not the parameter presets of the other engines.
"""

from __future__ import annotations

from pathlib import Path

from studio.taskkit import engine, params
from studio.taskkit.encode_presets import KEY as ENCODE_KEY
from studio.taskkit.params import PRESET_KEY

from . import encode, text
from .editor import FlashVSREditor
from .options import (
    GROUPS, IMPACTS, OPTIONS, REMOVED, default_values, sanitize, saved_value_problems, to_args,
    upgraded, validate,
)
from .presets import RENAMED, PresetStore

ENGINE = engine.EngineTools(
    "flashvsr", "FlashVSR+", "inference/run_stream.py",
    "The FlashVSR+ folder (the one with inference\\run_stream.py)",
    "FlashVSR+'s Python (empty: .venv\\Scripts\\python.exe in the FlashVSR+ folder)")


def translatable_strings() -> set[str]:
    """English texts held as data (for the translation check)."""
    found = set()
    for option in OPTIONS:
        for key in ("label", "description", "quality", "speed", "vram", "ram", "requires"):
            found.add(getattr(option, key))
        if isinstance(option.placeholder, str):
            found.add(option.placeholder)
        found.update(option.choice_labels.values())
    found.update(GROUPS)
    found.update(caption for _, caption in IMPACTS)
    return {text for text in found if text}


class FlashVSRTask(engine.EngineTask):
    label = "FlashVSR+"
    description = "Upscales the video with FlashVSR+ and encodes it"
    engine = ENGINE
    required_tools = ENGINE.required()
    parameters = params.parse_parameters(encode.ITEMS)
    json_progress = True
    default_encoding = "AV1 NVENC"
    temp_in_task_folder = False      # FlashVSR+'s .env sets TEMP (see the docstring)
    # Balanced, as FlashVSR+ measured it with AV1 NVENC, without the encoder's part.
    memory = (12, 20.5)

    def __init__(self, type_id, folder, tr):
        text.install(tr)
        super().__init__(type_id, folder, tr)

    def make_presets(self):
        return PresetStore()         # of options.py's options, not of the parameters

    # -- values -----------------------------------------------------------------
    def full_values(self, values: dict) -> dict:
        return sanitize({**default_values(), **encode.DEFAULTS, PRESET_KEY: "", ENCODE_KEY: "",
                         **values})

    def default_values(self) -> dict:
        values = self.full_values({PRESET_KEY: self.presets.default,
                                   ENCODE_KEY: self.default_encoding})
        self.presets.apply(self.presets.default, values)
        values.update(self.encodings.values(self.default_encoding) or {})
        return values

    def upgrade_values(self, values: dict) -> dict:
        """The encoding's (encode.py), then the processing options' (options.py). The presets got
        other values on 2026-12-25, Performance and FHD: Balanced again on 2027-01-01: a task
        saved with an earlier one keeps its own."""
        values = encode.upgraded(values)
        if any(key in values for key in REMOVED):       # (a user's own preset may be called so)
            name = values.get(PRESET_KEY, "")
            values = {**values, PRESET_KEY: RENAMED.get(name, name)}
        return upgraded(values)

    def saved_problems(self, values: dict) -> list[str]:
        # The processing options (options.py), then the encoding and audio settings.
        names = self.preset_keys()
        shared = {k: v for k, v in values.items() if k in self.by_name or k in names}
        return saved_value_problems({k: v for k, v in values.items() if k not in shared}) \
            + params.saved_problems(self.parameters, shared, names)

    def memory_needed(self, values: dict) -> float:
        """Within 2 GB of what FlashVSR+ measured for each preset: more with the attention caches
        (kept in RAM) in 16 instead of 8 bits and what Quality takes on the GPU, less with tiles
        (a part of the frame at a time)."""
        needed = super().memory_needed(values)
        values = self.full_values(values)
        if not needed:
            return needed
        size = (values["height"] / 1080) ** 2
        if values["attn_kernel"] != "int8_block_sparse":
            needed += 11.3 + 0.7 * size
        if values["split"] == "tile":
            needed -= 0.9 * size
        return needed

    def problems(self, values: dict) -> list[str]:
        """The processing options' (options.py), then the encoding and audio settings'."""
        return validate(self.full_values(values)) + super().problems(values)

    def summary_parts(self, values: dict) -> list[str]:
        """As the other engines': the height (when set), then the encoding."""
        size = [f"{values['height']}p"] if values.get("height") else []
        return [*size, self.encoding_name(values)]

    def create_editor(self, parent):
        return FlashVSREditor(self, parent)

    # -- running ------------------------------------------------------------------
    def stops_early(self, values: dict) -> bool:
        return bool(values.get("max_frames"))

    def command(self, values: dict, input_path: str, video: Path, python: str,
                folder: Path | None = None) -> list[str]:
        values = self.full_values(values)
        return [python, "-u", "-m", "inference.run_stream", "--progress-json", "--no-audio",
                *to_args(values, input_path, str(video), encode.to_args(values))]


TASK_TYPE = FlashVSRTask
