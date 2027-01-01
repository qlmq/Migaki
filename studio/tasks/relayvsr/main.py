"""Super-resolution with RelayVSR (its own ``inference.py`` in its own venv).

Made for the version of RelayVSR with the app's options (README, Super-resolution;
2027-01-02, with --height, the 2x model, all encoder options and the shared attention
ranges, which run each model in INT8 kernels of its own; its docs/usage.md lists them).
Started as ``python -u inference.py --progress-json --input
... --output <task folder>\\engine.mp4 --overwrite ...`` in its folder (the models
from its ``weights``: wan.safetensors and flash.safetensors, for the 2x model
wan_x2.safetensors and flash_x2.safetensors; it checks the chosen model's), then the input's
audio is added (``taskkit.engine``). Every option is passed, so the output does
not change when RelayVSR's defaults do.

Progress (``@@progress`` JSON, one event per window) and cancel (``cancel`` on
stdin, exit code 130) follow FlashVSR+'s agreement: ``json_progress``. The first
window compiles kernels, which RelayVSR keeps: about 1 s more the first time, 10 s with
Quality.

The built-in presets are RelayVSR's three levels (Quality = its defaults, Balanced = the
same reference interval with all the faster options, Performance = a longer interval too) at
FHD and 4K, which differ in the height only. The encoding (``taskkit.encoding``: the app's
shared encoding presets) and the audio are not part of them.

A model upscales exactly 4x or 2x. With --height (a multiple of 4; the width follows the
display aspect ratio, also a multiple of 4) RelayVSR resizes the input to a quarter or a
half of the output first. It plans what does not fit in GPU memory by itself. Wrong
options, missing weights, a size the encoder cannot take (a side over 4096 for h264_nvenc,
8192 for hevc_nvenc and av1_nvenc), no NVENC, the shared attention ranges on a GPU before the
RTX 30 series or too little memory end it before the models load, with the reason on stderr's
last line. It goes on with a warning in the log when the input is HDR (processed as SDR) and
when other programs leave too little GPU memory (slower).

Left out: --wan-offload-blocks / --wan-offload-kv (its ``auto`` fits them to the
free GPU memory), --dtype (always bf16: fp16 is slower and fp32 does not go with
the INT8 options), --device, --wan-checkpoint / --flash-checkpoint, --fps,
--start-frame, --max-frames.
"""

from __future__ import annotations

from pathlib import Path

from studio.taskkit import encoding, engine, params

ENGINE = engine.EngineTools(
    "relayvsr", "RelayVSR", "inference.py",
    "The RelayVSR folder (the one with inference.py)",
    "RelayVSR's Python (empty: .venv\\Scripts\\python.exe in the RelayVSR folder)")

CODEC_DESCRIPTION = (
    "The nvenc encoders run on the GPU, the libx264, libx265 and libsvtav1 ones on the CPU; ffv1 "
    "is lossless. libsvtav1 is slow and reserves about 12 GiB of memory (RAM and page file) at "
    "4K, 3.5 GiB at 1080p. Balanced and Performance are faster with hevc_nvenc than with "
    "libx264")


SIZE_MULTIPLE = 4            # RelayVSR's refvsr_inference/sizing.py

# English texts; the folder's translations/ja.json translates them. Defaults are
# RelayVSR's.
PARAMETERS = engine.EngineTask.with_audio([
    {"name": "size", "type": "choice", "group": "Upscaling", "label": "Output size",
     "default": "model",
     "choices": [{"value": "height", "label": "Height"},
                 {"value": "model", "label": "The model's scale"}],
     "description": "The model's scale: exactly 4 or 2 times the input"},
    {"name": "height", "type": "int", "group": "Upscaling", "label": "Height", "default": 2160,
     "min": 16, "max": 4320, "step": SIZE_MULTIPLE, "enabled_if": {"size": "height"},
     "description": "A multiple of 4. The width follows the input's display aspect ratio (also "
                    "a multiple of 4)"},
    {"name": "model_scale", "type": "choice", "group": "Upscaling", "label": "Model",
     "default": "auto",
     "choices": [{"value": "auto", "label": "Auto"}, {"value": "4", "label": "x4"},
                 {"value": "2", "label": "x2"}],
     "description": "With a height, Auto takes x4 when the video is enlarged 4 times or more and "
                    "x2 below that; otherwise x4. x2 needs wan_x2.safetensors and "
                    "flash_x2.safetensors in RelayVSR's weights folder"},
    {"name": "window_size", "type": "int", "group": "Upscaling", "label": "Reference interval",
     "default": 16, "min": 2, "max": 1000,
     "description": "The large model (Wan) makes a reference frame every this many frames "
                    "minus one; the small model (Flash) fills the frames between. Bigger is "
                    "faster, with a little less detail"},
    {"name": "flash_attention_range", "type": "choice", "group": "Upscaling",
     "label": "Small model: attention range", "default": "full",
     "choices": [{"value": "full", "label": "Full"}, {"value": "medium", "label": "Medium"},
                 {"value": "narrow", "label": "Narrow"},
                 {"value": "tile", "label": "Shared"}],
     "description": "How far around each point the small model looks. Smaller is faster; "
                    "Narrow softens very fast motion. Shared: neighbouring points look at one "
                    "common area; the fastest, and closer to Full than Medium. It needs int8 for "
                    "the small model's linear layers and attention, and a GPU of the RTX 30 series "
                    "or later"},
    {"name": "wan_attention_range", "type": "choice", "group": "Upscaling",
     "label": "Large model: attention range", "default": "full",
     "choices": [{"value": "full", "label": "Full"}, {"value": "tile", "label": "Shared"}],
     "enabled_if": {"wan_linear": "int8", "wan_attention": "int8"},
     "description": "Shared: neighbouring points look at one common area; faster, with almost "
                    "the same detail. It needs a GPU of the RTX 30 series or later"},
    {"name": "flash_overlap", "type": "choice", "group": "Upscaling",
     "label": "Frame between two intervals", "default": "decode",
     "choices": [{"value": "decode", "label": "Compute again"},
                 {"value": "reuse", "label": "Reuse"}],
     "description": "The last frame of a reference interval is also the first of the next. "
                    "Reuse: the small model goes on from what it remembers of it; faster, "
                    "almost the same output"},
    {"name": "seed", "type": "int", "group": "Upscaling", "label": "Seed", "default": 42,
     "min": 0, "max": 2 ** 31 - 1},
    {"name": "cpu_threads", "type": "int", "group": "Upscaling", "label": "CPU threads",
     "default": 8, "min": 1, "max": 256},
    engine.precision("wan_linear", "Large model: linear layers",
               "int8: about 15% faster and half the memory for the large model's weights; the "
               "output changes slightly"),
    engine.precision("wan_attention", "Large model: attention",
               "int8: about 5% faster; the output changes slightly"),
    engine.precision("flash_linear", "Small model: linear layers",
               "int8: about 10% faster; the output changes slightly"),
    engine.precision("flash_attention", "Small model: attention",
               "int8: about 12% faster; the output changes slightly"),
    *encoding.codec_parameters(description=CODEC_DESCRIPTION),
])

INT8 = {name: "int8" for name in ("wan_linear", "wan_attention", "flash_linear",
                                  "flash_attention")}
SHARED = {"flash_attention_range": "tile", "wan_attention_range": "tile",
          "flash_overlap": "reuse"}
LEVELS = {
    "Quality": {},                                   # RelayVSR's defaults
    "Balanced": {**SHARED, **INT8},
    "Performance": {"window_size": 24, **SHARED, **INT8},
}
PRESETS = {f"{size}: {level}": {"size": "height", "height": height, **values}
           for size, height in (("FHD", 1080), ("4K", 2160)) for level, values in LEVELS.items()}
# Until 2026-12-31 Balanced had an interval of 24, as Performance now, and Performance one of 32,
# which no preset has any more: (preset, interval) saved then -> the name now.
RENAMED = {(name, interval): new for size in ("FHD", "4K") for name, interval, new in (
    (f"{size}: Balanced", 24, f"{size}: Performance"), (f"{size}: Performance", 32, ""))}


def translatable_strings() -> set[str]:
    """English texts held as data (for the translation check)."""
    return engine.parameter_strings(PARAMETERS, PRESETS)


class RelayVSRTask(engine.EngineTask):
    label = "RelayVSR"
    description = "Upscales the video with RelayVSR (a large and a small model in turn)"
    engine = ENGINE
    required_tools = ENGINE.required()
    parameters = PARAMETERS
    json_progress = True
    built_in = PRESETS
    default_preset = "4K: Balanced"
    default_encoding = "H.264 x264"
    memory = (14, 21)       # Balanced and Performance, by RelayVSR's own check before it loads

    def upgrade_values(self, values: dict) -> dict:
        """Values saved earlier run as they did then. Before the levels of 2026-12-31: only the
        presets' names change (RENAMED). Before the shared attention ranges (2026-12-24):
        without them, whatever the default preset has now. Before --height and the 2x model
        (2026-12-21): always 4x, presets named by the level only (their values are kept; the
        names are gone)."""
        values = super().upgrade_values(values)
        if "window_size" in values:
            values = {"wan_attention_range": "full", "flash_overlap": "decode", **values}
            renamed = RENAMED.get((values.get(params.PRESET_KEY), values["window_size"]))
            if renamed is not None:
                values[params.PRESET_KEY] = renamed
        if "size" in values or "window_size" not in values:
            return values
        values = {**values, "size": "model", "model_scale": "4"}
        if values.get(params.PRESET_KEY) in LEVELS:
            values[params.PRESET_KEY] = ""
        return values

    def wan_range(self, values: dict) -> str:
        """RelayVSR refuses the large model's shared range without INT8 (the choice is hidden
        then)."""
        applies = params.applies(self.by_name["wan_attention_range"], values)
        return values["wan_attention_range"] if applies else "full"

    def memory_needed(self, values: dict) -> float:
        """What its own check asks for, and up to 2 GB more (1080p to 4K). Only the large model
        counts: without its shared range the attention cache is twice as large, and in bf16 so
        are its weights."""
        needed = super().memory_needed(values)
        values = self.full_values(values)
        if not needed or self.wan_range(values) == "tile":
            return needed
        size = (values["height"] / 1080) ** 2
        return needed + (0.4 + 1.6 * size if values["wan_linear"] == "int8" else 6.3 + 1.4 * size)

    def encoder_memory(self, values: dict) -> float:
        """It encodes in its own process, and ``memory`` has the 6 GB its check allows for that:
        only NVENC's GPU memory and SVT-AV1 come on top."""
        if values["codec"].endswith("_nvenc"):
            return 0.25 + 0.55 * (values["height"] / 1080) ** 2
        return super().encoder_memory(values) if values["codec"] == "libsvtav1" else 0

    def problems(self, values: dict) -> list[str]:
        found = super().problems(values)
        values = self.full_values(values)
        if not found and values["size"] == "height" and values["height"] % SIZE_MULTIPLE:
            found.append(self.tr("Height must be a multiple of {number}").format(
                number=SIZE_MULTIPLE))
        if not found and values["flash_attention_range"] == "tile" \
                and "bf16" in (values["flash_linear"], values["flash_attention"]):
            found.append(self.tr("The shared attention range needs int8 for the small model's "
                                 "linear layers and attention"))
        return found

    def summary_parts(self, values: dict) -> list[str]:
        size = f"{values['height']}p" if values["size"] == "height" else \
            "×2" if values["model_scale"] == "2" else "×4"
        return [size, self.encoding_name(values)]

    def command(self, values: dict, input_path: str, video: Path, python: str,
                folder: Path) -> list[str]:
        return [python, "-u", "inference.py", "--progress-json",
                "--input", input_path, "--output", str(video),
                *(["--height", str(values["height"])] if values["size"] == "height" else []),
                "--model-scale", values["model_scale"],
                "--window-size", str(values["window_size"]),
                "--flash-attention-range", values["flash_attention_range"],
                "--wan-attention-range", self.wan_range(values),
                "--flash-overlap", values["flash_overlap"],
                "--wan-linear", values["wan_linear"], "--wan-attention", values["wan_attention"],
                "--flash-linear", values["flash_linear"],
                "--flash-attention", values["flash_attention"],
                "--dtype", "bf16", "--seed", str(values["seed"]),
                "--cpu-threads", str(values["cpu_threads"]),
                *encoding.codec_args(values), "--overwrite"]


TASK_TYPE = RelayVSRTask
