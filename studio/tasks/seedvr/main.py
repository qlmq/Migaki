"""Super-resolution with SeedVR2 (the SeedVR fork's own ``inference.py`` in its own venv).

Made for the version of the fork that has ``inference.py`` and ``seedvr_infer`` (the
original's scripts need flash-attn and take a whole video at once) with FP16 kernels for both
parts (``--vae-dtype fp16-fast``, ``--dit-linear fp16``; 2026-12-25). Started as ``python -u
inference.py --progress-json --input ... --output <task folder>\\engine.mp4 --model-dir
<folder>\\ckpts ...`` in its folder, then the input's audio is added (``taskkit.engine``).
Every option is passed, so the output does not change when the engine's defaults do.

Progress (``@@progress`` JSON) and cancel (``cancel`` on stdin, exit code 130) follow the
same agreement as the other engines': ``json_progress``. The engine works on minutes of
frames before it writes the first of them, so its chunks count the work done, in frames.
The output has every frame of the input, at a height (the width from the display aspect
ratio, even) or at the input's size times the scale; one with an odd side is written 4:4:4
(``prepare``).

The built-in presets are both the 7B model, and take the coarse colors from the input, since
the model alone shifts them. Quality computes in FP16 with the engine's own kernels (BF16, the
original's, has coarser steps than 10-bit video), Balanced everything it can in INT8: about
1.9 times as fast. The 3B model is hardly faster (the encoder and the decoder take most of
the time) and saves memory only. The first run ever with either takes half a minute longer.

Wrong options, missing model files, an encoder that cannot open and too little memory end
it before the model loads, with the reason on stderr's last line.

Left out: --fps, --frames, --device.
"""

from __future__ import annotations

from pathlib import Path

from studio import media
from studio.taskkit import encoding, engine
from studio.taskkit.base import RunContext

ENGINE = engine.EngineTools(
    "seedvr", "SeedVR2", "inference.py",
    "The SeedVR folder (the one with inference.py and ckpts)",
    "SeedVR2's Python (empty: .venv\\Scripts\\python.exe in the SeedVR folder)")

# English texts; the folder's translations/ja.json translates them. Defaults are the
# engine's, but for the size (its own: about as many pixels as 1280x720).
PARAMETERS = engine.EngineTask.with_audio([
    {"name": "size", "type": "choice", "group": "Upscaling", "label": "Output size",
     "default": "height",
     "choices": [{"value": "height", "label": "Height"},
                 {"value": "factor", "label": "A multiple of the input"}]},
    {"name": "height", "type": "int", "group": "Upscaling", "label": "Height", "default": 2160,
     "min": 16, "max": 4320, "step": 2, "enabled_if": {"size": "height"},
     "description": "The width follows the input's display aspect ratio (an even number)"},
    {"name": "scale", "type": "float", "group": "Upscaling", "label": "Scale", "default": 2.0,
     "min": 1.0, "max": 8.0, "step": 0.5, "decimals": 2, "enabled_if": {"size": "factor"},
     "description": "The output's size as a multiple of the input's (each side rounded)"},
    {"name": "model", "type": "choice", "group": "Upscaling", "label": "Model",
     "default": "3b",
     "description": "7B has more detail, and takes a little longer and 10 GB more memory (5 GB "
                    "with int8 linear layers). 7B sharp needs its own file in SeedVR's ckpts "
                    "folder (seedvr2_ema_7b_sharp_fp16.safetensors)",
     "choices": [{"value": "3b", "label": "3B"},
                 {"value": "7b", "label": "7B"},
                 {"value": "7b-sharp", "label": "7B sharp"}]},
    {"name": "color_fix", "type": "choice", "group": "Upscaling", "label": "Color correction",
     "default": "none",
     "description": "The model makes colors a little stronger. Wavelet: the coarse colors and "
                    "tones of the input. LAB: the input's distribution of colors as well",
     "choices": [{"value": "none", "label": "None"},
                 {"value": "wavelet", "label": "Wavelet"},
                 {"value": "lab", "label": "LAB"}]},
    {"name": "seed", "type": "int", "group": "Upscaling", "label": "Seed", "default": 666,
     "min": 0, "max": 2 ** 31 - 1},
    {"name": "window", "type": "int", "group": "Parts of the video", "label": "Window length",
     "default": 21, "min": 1, "max": 61,
     "description": "What the model restores together, in steps of 4 frames (21: 81 frames). "
                    "Longer keeps details steadier and takes more GPU memory"},
    {"name": "overlap", "type": "int", "group": "Parts of the video", "label": "Window overlap",
     "default": 3, "min": 0, "max": 30,
     "description": "What neighbouring windows share and blend, in steps of 4 frames; at most "
                    "half a window"},
    {"name": "windows", "type": "int", "group": "Parts of the video",
     "label": "Windows at a time", "default": 3, "min": 1, "max": 16,
     "description": "Encoded and decoded in one go. More: fewer joins, and more memory (at 4K "
                    "4 GB each)"},
    {"name": "vae_tile", "type": "int", "group": "Parts of the video", "label": "Tile size",
     "default": 896, "min": 256, "max": 2048, "step": 32,
     "description": "The picture is encoded and decoded in tiles of up to this many pixels "
                    "squared. Larger is a little faster, but not better, and takes more GPU memory "
                    "(896: 11 GB, 9 GB with fp16-fast, 5 GB with int8)"},
    {"name": "vae_tile_overlap", "type": "int", "group": "Parts of the video",
     "label": "Tile overlap", "default": 64, "min": 32, "max": 512, "step": 8,
     "description": "In pixels; at most a quarter of the tile size"},
    {"name": "vae_dtype", "type": "choice", "group": "Precision", "label": "Encoder and decoder",
     "default": "bf16", "choices": ["bf16", "fp16", "fp16-fast", "int8"],
     "description": "fp16: finer steps in the output than bf16, as fast. fp16-fast: like fp16, "
                    "about 2.3 times as fast, and a fifth less GPU memory. int8: about 4.2 times "
                    "as fast, and less than half the GPU memory; the output changes slightly"},
    {"name": "dit_linear", "type": "choice", "group": "Precision", "label": "Linear layers",
     "default": "bf16", "choices": ["bf16", "fp16", "int8"],
     "description": "fp16: the model about 1.5 times as fast as with bf16, and a little more "
                    "exact. int8: about 3 times as fast, and half the memory for its weights; "
                    "the output changes slightly"},
    *encoding.codec_parameters(),
])


def translatable_strings() -> set[str]:
    """English texts held as data (for the translation check)."""
    return engine.parameter_strings(PARAMETERS, PRESETS)


QUALITY = {"size": "height", "model": "7b", "color_fix": "wavelet", "vae_dtype": "fp16-fast",
           "dit_linear": "fp16"}
BALANCED = {**QUALITY, "vae_dtype": "int8", "dit_linear": "int8"}
# Changes from the defaults above.
PRESETS = {
    "FHD: Quality": {**QUALITY, "height": 1080},
    "FHD: Balanced": {**BALANCED, "height": 1080},
    "4K: Quality": {**QUALITY, "height": 2160},
    "4K: Balanced": {**BALANCED, "height": 2160},
}


def output_size(facts: media.VideoFacts, values: dict) -> tuple[int, int]:
    """(width, height) as the engine makes it: size_for_height (display aspect ratio, even
    width; media.size_for_height) or scaled_size (each side rounded half up)."""
    if values["size"] == "height":
        return media.size_for_height(facts, values["height"])
    scale = values["scale"]
    return int(facts.width * scale + 0.5), int(facts.height * scale + 0.5)


class SeedVRTask(engine.EngineTask):
    label = "SeedVR2"
    description = "Restores and upscales the video with SeedVR2 (a large one-step model; slow)"
    engine = ENGINE
    required_tools = ENGINE.required()
    parameters = PARAMETERS
    json_progress = True
    built_in = PRESETS
    default_preset = "4K: Balanced"
    default_encoding = "H.264 x264"
    memory = (22, 34)       # Balanced, by the engine's own check before it loads

    def upgrade_values(self, values: dict) -> dict:
        """Values saved before INT8 (2026-12-24) run as they did then: the linear layers in
        bf16, whatever the default preset has now."""
        values = super().upgrade_values(values)
        return {"dit_linear": "bf16", **values} if "vae_dtype" in values else values

    def memory_needed(self, values: dict) -> float:
        """By the engine's check too (within 2 GB): the model's weights (INT8 halves them) and
        the GPU memory of the decoder."""
        needed = super().memory_needed(values)
        if not needed:
            return needed
        values = self.full_values(values)
        small = values["model"] == "3b"
        if small:
            needed -= 5
        if values["dit_linear"] != "int8":
            needed += 3.5 if small else 8.5
        return needed + {"int8": 0, "fp16-fast": 4}.get(values["vae_dtype"], 6)

    def problems(self, values: dict) -> list[str]:
        found = super().problems(values)
        values = self.full_values(values)
        if 2 * values["overlap"] > values["window"]:
            found.append(self.tr("The window overlap must be at most half the window length"))
        if 4 * values["vae_tile_overlap"] > values["vae_tile"]:
            found.append(self.tr("The tile overlap must be at most a quarter of the tile size"))
        return found

    def summary_parts(self, values: dict) -> list[str]:
        size = f"{values['height']}p" if values["size"] == "height" else f"×{values['scale']:g}"
        return [size, self.encoding_name(values)]

    def command(self, values: dict, input_path: str, video: Path, python: str,
                folder: Path) -> list[str]:
        return [python, "-u", "inference.py", "--progress-json",
                "--input", input_path, "--output", str(video),
                "--model-dir", str(folder / "ckpts"), "--model", values["model"],
                *(["--height", str(values["height"])] if values["size"] == "height"
                  else ["--scale", f"{values['scale']:g}"]),
                "--seed", str(values["seed"]), "--color-fix", values["color_fix"],
                "--window", str(values["window"]), "--overlap", str(values["overlap"]),
                "--windows", str(values["windows"]), "--vae-dtype", values["vae_dtype"],
                "--dit-linear", values["dit_linear"],
                "--vae-tile", str(values["vae_tile"]),
                "--vae-tile-overlap", str(values["vae_tile_overlap"]),
                *encoding.codec_args(values)]

    def prepare(self, context: RunContext, values: dict, folder: Path, state: dict) -> None:
        facts = media.probe_video(str(context.input))
        if facts is not None:          # (else the engine says what is wrong with it)
            self.allow_odd_size(context, values, *output_size(facts, values))


TASK_TYPE = SeedVRTask
