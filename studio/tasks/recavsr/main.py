"""Super-resolution with ReCaVSR (its own ``inference.py`` in its own venv).

Made for the version of ReCaVSR with the app's options (README, Super-resolution;
2027-01-01, with the faster INT8; ``inference.py --help``).
Started as ``python -u inference.py --progress-json --input ... --output <task
folder>\\engine.mp4 ...`` in its folder (the model from its ``checkpoints``), then the
input's audio is added (``taskkit.engine``). Every option is passed, so the output
does not change when ReCaVSR's defaults do. INT8 does not go with compiling the same
part (the settings are hidden then), nor with the Wan decoder.

Progress (``@@progress`` JSON, one event per block: 21 frames, then 8 each) and
cancel (``cancel`` on stdin, exit code 130) follow FlashVSR+'s agreement:
``json_progress``. With compiling, the first block takes minutes at a new size; with INT8,
about half a minute the first time ever.

The built-in presets are named like FlashVSR+'s: FHD and 4K differ in the height,
Balanced is INT8 everywhere (no Performance yet). The encoding (``taskkit.encoding``: the app's
shared encoding presets) and the audio are not part of them.
The size is --height (the width from the display aspect ratio, even) or --scale, never both.

An output with an odd side needs a 4:4:4 pixel format, so ``prepare`` takes the
chosen one's 4:4:4 counterpart then (hevc_nvenc and av1_nvenc have none). ReCaVSR
plans by itself what stays in GPU memory; wrong options or too little memory (bf16 at
4K: about 18 GiB of RAM; for the virtual memory see ``memory_needed``) end it before the model
loads, with the reason on stderr's last line. HDR input is processed as SDR, with a
warning in the log.

Left out: --dit-offload-blocks / --dit-offload-kv (its ``auto`` fits them to the free
GPU memory), --device, --model-dir, --decoder-checkpoint, --fps, --frames.
"""

from __future__ import annotations

from pathlib import Path

from studio import media
from studio.taskkit import encoding, engine, params
from studio.taskkit.base import RunContext, TaskError

ENGINE = engine.EngineTools(
    "recavsr", "ReCaVSR", "inference.py",
    "The ReCaVSR folder (the one with inference.py)",
    "ReCaVSR's Python (empty: .venv\\Scripts\\python.exe in the ReCaVSR folder)")

COMPILE_MODES = ["default", "reduce-overhead", "max-autotune-no-cudagraphs"]

BF16 = {"dit_linear": "bf16", "dit_attention": "bf16"}

COMPILE_NOTE = (
    "About 3% faster per frame, but it starts about half a minute later (minutes the first time "
    "at a size): only for very long videos. Not with int8")


def _compile(name: str, label: str, enabled_if: dict) -> dict:
    return {"name": name, "type": "bool", "group": "Speed", "label": label, "default": False,
            "enabled_if": enabled_if, "description": COMPILE_NOTE}


# English texts; the folder's translations/ja.json translates them. Defaults are
# ReCaVSR's.
PARAMETERS = engine.EngineTask.with_audio([
    {"name": "size", "type": "choice", "group": "Upscaling", "label": "Output size",
     "default": "factor",
     "choices": [{"value": "height", "label": "Height"},
                 {"value": "factor", "label": "A multiple of the input"}]},
    {"name": "height", "type": "int", "group": "Upscaling", "label": "Height", "default": 2160,
     "min": 16, "max": 4320, "step": 2, "enabled_if": {"size": "height"},
     "description": "The width follows the input's display aspect ratio (an even number)"},
    {"name": "scale", "type": "float", "group": "Upscaling", "label": "Scale", "default": 4.0,
     "min": 1.0, "max": 8.0, "step": 0.5, "decimals": 2, "enabled_if": {"size": "factor"},
     "description": "The output's size as a multiple of the input's (each side rounded)"},
    {"name": "color_fix", "type": "choice", "group": "Upscaling", "label": "Color correction",
     "default": "none",
     "description": "Match each frame's colors to the input frame's",
     "choices": [{"value": "none", "label": "None"},
                 {"value": "adain", "label": "AdaIN"},
                 {"value": "wavelet", "label": "Wavelet"}]},
    {"name": "decoder", "type": "choice", "group": "Upscaling", "label": "Decoder",
     "default": "flashdecoder",
     "description": "FlashDecoder is ReCaVSR's own; the Wan decoder needs vae.safetensors in "
                    "ReCaVSR's checkpoints folder",
     "choices": [{"value": "flashdecoder", "label": "FlashDecoder"},
                 {"value": "wan", "label": "Wan"}]},
    {"name": "seed", "type": "int", "group": "Upscaling", "label": "Seed", "default": 42,
     "min": 0, "max": 2 ** 31 - 1},
    engine.precision("dit_linear", "Linear layers",
               "int8: faster, and half the memory for the model's weights; the output changes "
               "slightly"),
    engine.precision("dit_attention", "Attention",
               "int8: faster; the output changes slightly"),
    engine.precision("lq_proj", "Input layers",
               "The layers that take the input video into the model. int8: faster; the output "
               "changes slightly"),
    {**engine.precision("decoder_precision", "FlashDecoder",
                        "int8: faster; the output changes slightly"),
     "enabled_if": {"decoder": "flashdecoder"}},
    {"name": "window_h", "type": "int", "group": "Speed", "label": "Attention window height",
     "default": 22, "min": 1, "max": 1024,
     "description": "In tokens (32 pixels of the output each), not pixels"},
    {"name": "window_w", "type": "int", "group": "Speed", "label": "Attention window width",
     "default": 40, "min": 1, "max": 1024,
     "description": "In tokens (32 pixels of the output each), not pixels"},
    _compile("compile_blocks", "Compile the model", BF16),
    {"name": "compile_mode", "type": "choice", "group": "Speed", "label": "Compile mode",
     "default": "default", "enabled_if": {"compile_blocks": True, **BF16},
     "choices": [{"value": m, "label": m} for m in COMPILE_MODES]},
    _compile("compile_decoder", "Compile the decoder", {"decoder_precision": "bf16"}),
    {"name": "channels_last", "type": "bool", "group": "Speed",
     "label": "Channels-last decoder layout", "default": True,
     "enabled_if": {"decoder": "wan"},
     "description": "A memory layout for the Wan decoder (FlashDecoder does not use it)"},
    *encoding.codec_parameters(),
])


def translatable_strings() -> set[str]:
    """English texts held as data (for the translation check)."""
    return engine.parameter_strings(PARAMETERS, PRESETS)


INT8 = {name: "int8" for name in ("dit_linear", "dit_attention", "lq_proj", "decoder_precision")}
# Changes from the defaults above (Balanced: INT8).
PRESETS = {
    "FHD: Quality": {"size": "height", "height": 1080},
    "FHD: Balanced": {"size": "height", "height": 1080, **INT8},
    "4K: Quality": {"size": "height", "height": 2160},
    "4K: Balanced": {"size": "height", "height": 2160, **INT8},
}


def output_size(facts: media.VideoFacts, values: dict) -> tuple[int, int]:
    """(width, height) as ReCaVSR makes it: size_for_height (display aspect ratio, even
    width; media.size_for_height) or scaled_size (each side rounded half up)."""
    if values["size"] == "height":
        return media.size_for_height(facts, values["height"])
    scale = values["scale"]
    return int(facts.width * scale + 0.5), int(facts.height * scale + 0.5)


class ReCaVSRTask(engine.EngineTask):
    label = "ReCaVSR"
    description = "Upscales the video with ReCaVSR (one-step streaming diffusion, Wan2.2)"
    engine = ENGINE
    required_tools = ENGINE.required()
    parameters = PARAMETERS
    json_progress = True
    built_in = PRESETS
    default_preset = "4K: Balanced"
    default_encoding = "H.264 x264"
    memory = (17, 23)       # with INT8 everywhere, by ReCaVSR's own check before it loads

    def upgrade_values(self, values: dict) -> dict:
        """Values saved earlier run as they did then. Before 2026-12-24: no INT8 for the input
        layers and FlashDecoder (bf16, whatever the default preset has now), and compiling was
        "auto", "on" or "off" (auto is off now, as in ReCaVSR). Before --height (2026-12-21):
        only a scale, and the preset Default."""
        values = dict(super().upgrade_values(values))
        if "scale" in values:
            values.setdefault("lq_proj", "bf16")
            values.setdefault("decoder_precision", "bf16")
        if "size" not in values and "scale" in values:
            values["size"] = "factor"
            values.setdefault("dit_linear", "bf16")
            values.setdefault("dit_attention", "bf16")
            if values.get(params.PRESET_KEY) == engine.DEFAULT_PRESET:
                values[params.PRESET_KEY] = ""
        for name in ("compile_blocks", "compile_decoder"):
            if values.get(name) in ("auto", "on", "off"):
                values[name] = values[name] == "on"
        return values

    def memory_needed(self, values: dict) -> float:
        """More unless everything is INT8 (the Wan decoder never is): in bf16, 25 GiB at 1080p
        and 36 at 4K."""
        needed = super().memory_needed(values)
        values = self.full_values(values)
        if not needed or (values["decoder"] == "flashdecoder"
                          and all(values[name] == "int8" for name in INT8)):
            return needed
        return needed + 6.3 + 1.7 * (values["height"] / 1080) ** 2

    def summary_parts(self, values: dict) -> list[str]:
        size = f"{values['height']}p" if values["size"] == "height" else f"×{values['scale']:g}"
        return [size, self.encoding_name(values)]

    def command(self, values: dict, input_path: str, video: Path, python: str,
                folder: Path) -> list[str]:
        args = [python, "-u", "inference.py", "--progress-json",
                "--input", input_path, "--output", str(video),
                *(["--height", str(values["height"])] if values["size"] == "height"
                  else ["--scale", f"{values['scale']:g}"]),
                "--color-fix", values["color_fix"],
                "--decoder", values["decoder"],
                "--window", str(values["window_h"]), str(values["window_w"]),
                "--dit-linear", values["dit_linear"], "--dit-attention", values["dit_attention"],
                "--lq-proj", values["lq_proj"], "--decoder-precision",
                values["decoder_precision"] if values["decoder"] == "flashdecoder" else "bf16",
                "--seed", str(values["seed"]), *encoding.codec_args(values)]
        for name in ("compile_blocks", "compile_decoder"):
            on = values[name] and params.applies(self.by_name[name], values)
            args.append(("--" if on else "--no-") + name.replace("_", "-"))
        if params.applies(self.by_name["compile_mode"], values):
            args += ["--compile-mode", values["compile_mode"]]
        if values["decoder"] == "wan":
            args.append("--channels-last-decoder" if values["channels_last"]
                        else "--no-channels-last-decoder")
        return args

    def prepare(self, context: RunContext, values: dict, folder: Path, state: dict) -> None:
        tr = self.tr
        vae = folder / "checkpoints" / "vae.safetensors"
        if values["decoder"] == "wan" and not vae.is_file():
            raise TaskError(tr("The Wan decoder needs vae.safetensors in ReCaVSR's checkpoints "
                               "folder (download it from Hugging Face: kopper/ReCaVSR)"))
        facts = media.probe_video(str(context.input))
        if facts is None:
            return                     # ReCaVSR says what is wrong with it
        self.allow_odd_size(context, values, *output_size(facts, values))


TASK_TYPE = ReCaVSRTask
