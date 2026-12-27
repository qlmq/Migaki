"""Upscaling, noise removal and sharpening with NVIDIA's RTX Video Super Resolution.

There is no engine folder with code: the task's own ``upscale.py`` is run with the Python of
an environment that has PyTorch (CUDA) and NVIDIA's ``nvidia-vfx`` package (made for the
0.2.1.0 version). The tool ``rtxvsr`` is the folder with that ``.venv``; ``INSTALLER`` makes it
(Preferences > Tools > Install...).

nvidia-vfx is under NVIDIA's own license. It allows passing the package on only as part of a
product and under conditions, so the app does not contain it: it comes from NVIDIA's server
to the user's PC, after the user has accepted the license. Measurements of it may not be
published: no speeds or comparisons in this code, the README or the texts.

``upscale.py`` decodes and encodes with the app's ffmpeg (``encoding.ffmpeg_args``, as the
FFmpeg task) and otherwise follows the other engines' agreement (``json_progress``: the
progress lines, the cancel, the reason on stderr's last line); ``taskkit.engine`` adds the
audio.

nvidia-vfx takes one frame at a time, in 10-bit RGB here. Its modes for upscaling need an
output at least as large as the input on both sides, those for noise and blur one of the same
size; both are checked before the start. Output at a height has square pixels, otherwise
the input's pixel shape is kept. HDR is processed as SDR (with a warning in the log).
"""

from __future__ import annotations

from pathlib import Path

from studio import media, tools
from studio.installer import Installer, Step
from studio.taskkit import encoding, engine
from studio.taskkit.base import RunContext, TaskError

# The versions the task was made with and checked with.
INSTALLER = Installer(
    name="rtxvsr", label="RTX VSR",
    contents=(
        "Python 3.14, if uv does not have it yet (github.com)",
        "PyTorch 2.16.0 with NVIDIA's CUDA 13.2 libraries (download.pytorch.org)",
        "nvidia-vfx 0.2.1.0, NVIDIA's RTX Video Super Resolution (pypi.org, pypi.nvidia.com)",
        "NumPy 2.5.5 (pypi.org)"),
    licenses=(
        ("NVIDIA Software License Agreement (nvidia-vfx)",
         "https://www.nvidia.com/en-us/agreements/enterprise-software/"
         "nvidia-software-license-agreement/"),
        ("Product-Specific Terms for NVIDIA AI Products (nvidia-vfx)",
         "https://www.nvidia.com/en-us/agreements/enterprise-software/"
         "product-specific-terms-for-ai-products/"),
        ("NVIDIA Open Model License Agreement (nvidia-vfx)",
         "https://www.nvidia.com/en-us/agreements/enterprise-software/"
         "nvidia-open-model-license/"),
        ("CUDA Toolkit End User License Agreement (CUDA)",
         "https://docs.nvidia.com/cuda/eula/index.html"),
        ("PyTorch License", "https://github.com/pytorch/pytorch/blob/main/LICENSE"),
        ("NumPy License", "https://numpy.org/doc/stable/license.html")),
    needs="Needs an RTX GPU with driver 570.65 or newer.",
    steps=(
        Step("Making the Python environment",
             ("{uv}", "venv", "--no-project", "--relocatable", "--python", "3.14", ".venv")),
        Step("Installing PyTorch",
             ("{uv}", "pip", "install", "--python", "{python}", "torch==2.16.0+cu132",
              "--index-url", "https://download.pytorch.org/whl/cu132")),
        Step("Installing nvidia-vfx and NumPy",
             ("{uv}", "pip", "install", "--python", "{python}", "nvidia-vfx==0.2.1.0",
              "numpy==2.5.5")),
        Step("Checking that it loads", ("{python}", "-c", "import torch, numpy, nvvfx"))),
    download_gb=2.6, disk_gb=4)
ENGINE = engine.EngineTools(
    "rtxvsr", "RTX VSR", str(engine.VENV_PYTHON),
    "The folder whose .venv has PyTorch (CUDA) and nvidia-vfx (for RTX VSR)",
    "RTX VSR's Python (empty: .venv\\Scripts\\python.exe in the RTX VSR folder)",
    installer=INSTALLER)
SCRIPT = Path(__file__).with_name("upscale.py")

UPSCALING = ["standard", "highbitrate", "streaming"]
SAME_SIZE = ["denoise", "deblur"]
# (mode, level) -> the name of nvidia-vfx's QualityLevel.
PREFIX = {"standard": "", "highbitrate": "HIGHBITRATE_", "streaming": "STREAMING_",
          "denoise": "DENOISE_", "deblur": "DEBLUR_"}
MODES = {"standard": "Upscale: compressed video", "highbitrate": "Upscale: high-bitrate video",
         "streaming": "Upscale: clean video, sharper", "denoise": "Remove noise (same size)",
         "deblur": "Remove blur (same size)"}

# English texts; the folder's translations/ja.json translates them.
PARAMETERS = engine.EngineTask.with_audio([
    {"name": "mode", "type": "choice", "group": "Upscaling", "label": "Mode",
     "default": "standard",
     "description": "Compressed video: also removes compression artifacts (DVD, broadcasts, "
                    "streams). High-bitrate video: keeps the detail of sources with few "
                    "artifacts. Clean video, sharper: also reduces camera noise and blur (RTX "
                    "30 series or newer)",
     "choices": [{"value": value, "label": label} for value, label in MODES.items()]},
    {"name": "level", "type": "choice", "group": "Upscaling", "label": "Level",
     "default": "high", "enabled_if": {"mode": ["standard", "highbitrate", *SAME_SIZE]},
     "description": "For upscaling, higher levels keep more detail and are slower. For noise and "
                    "blur, they are stronger: noise removal also softens fine texture",
     "choices": [{"value": "low", "label": "Low"}, {"value": "medium", "label": "Medium"},
                 {"value": "high", "label": "High"}, {"value": "ultra", "label": "Ultra"}]},
    {"name": "streaming_level", "type": "choice", "group": "Upscaling", "label": "Level",
     "default": "ultra", "enabled_if": {"mode": "streaming"},
     "choices": [{"value": "medium", "label": "Medium"}, {"value": "ultra", "label": "Ultra"}]},
    {"name": "strength", "type": "float", "group": "Upscaling", "label": "Strength",
     "default": 1.0, "min": 0.0, "max": 1.0, "step": 0.1, "decimals": 2,
     "description": "How much of the effect is applied (1: all of it)"},
    {"name": "size", "type": "choice", "group": "Upscaling", "label": "Output size",
     "default": "height", "enabled_if": {"mode": UPSCALING},
     "description": "Made for up to 4 times the input's size, from inputs of 360 lines or more. "
                    "It cannot be smaller than the input",
     "choices": [{"value": "height", "label": "Height"},
                 {"value": "factor", "label": "A multiple of the input"}]},
    {"name": "height", "type": "int", "group": "Upscaling", "label": "Height", "default": 2160,
     "min": 16, "max": 4320, "step": 2, "enabled_if": {"size": "height", "mode": UPSCALING},
     "description": "The width follows the input's display aspect ratio (an even number)"},
    {"name": "scale", "type": "float", "group": "Upscaling", "label": "Scale", "default": 2.0,
     "min": 1.0, "max": 8.0, "step": 0.5, "decimals": 2,
     "enabled_if": {"size": "factor", "mode": UPSCALING},
     "description": "The output's size as a multiple of the input's (each side rounded)"},
    *encoding.codec_parameters(),
])


def translatable_strings() -> set[str]:
    """English texts held as data (for the translation check)."""
    return engine.parameter_strings(PARAMETERS, PRESETS)


QUALITY = {"mode": "standard", "level": "ultra", "size": "height"}
BALANCED = {**QUALITY, "level": "high"}
# Changes from the defaults above.
PRESETS = {
    "FHD: Quality": {**QUALITY, "height": 1080},
    "FHD: Balanced": {**BALANCED, "height": 1080},
    "4K: Quality": {**QUALITY, "height": 2160},
    "4K: Balanced": {**BALANCED, "height": 2160},
}


def output_size(facts: media.VideoFacts, values: dict) -> tuple[int, int]:
    """(width, height) of the output."""
    if values["mode"] in SAME_SIZE:
        return facts.width, facts.height
    if values["size"] == "height":
        return media.size_for_height(facts, values["height"])
    scale = values["scale"]
    return int(facts.width * scale + 0.5), int(facts.height * scale + 0.5)


class RTXVSRTask(engine.EngineTask):
    label = "RTX VSR"
    description = ("Upscales the video, or removes noise or blur, with NVIDIA's RTX Video Super "
                   "Resolution (an RTX GPU is needed)")
    engine = ENGINE
    required_tools = ENGINE.required()
    parameters = PARAMETERS
    json_progress = True
    built_in = PRESETS
    default_preset = "4K: Balanced"
    default_encoding = "H.264 x264"
    memory = (3, 3.5)       # PyTorch and the frames underway

    def memory_needed(self, values: dict) -> float:
        """0 too when the output is as large as the input."""
        return 0 if self.full_values(values)["mode"] in SAME_SIZE else super().memory_needed(values)

    def quality_level(self, values: dict) -> str:
        mode = values["mode"]
        level = values["streaming_level" if mode == "streaming" else "level"]
        return PREFIX[mode] + level.upper()

    def problems(self, values: dict) -> list[str]:
        found = super().problems(values)
        try:
            encoding.ffmpeg_args(self.full_values(values), None)
        except ValueError:
            found.append(self.tr("The encoder's parameters must be pairs: -name value"))
        return found

    def summary_parts(self, values: dict) -> list[str]:
        parts = [] if values["mode"] == "standard" else [self.tr(MODES[values["mode"]])]
        if values["mode"] in UPSCALING:
            parts.append(f"{values['height']}p" if values["size"] == "height"
                         else f"×{values['scale']:g}")
        return [*parts, self.encoding_name(values)]

    def prepare(self, context: RunContext, values: dict, folder: Path, state: dict) -> None:
        facts = media.probe_video(str(context.input))
        if facts is None:
            raise TaskError(self.tr("ffprobe cannot read the input's video"))
        width, height = output_size(facts, values)
        if width < facts.width or height < facts.height:
            raise TaskError(self.tr(
                "The output would be {width}x{height}, smaller than the input ({from_width}x"
                "{from_height}): RTX VSR cannot do that. Choose a larger size").format(
                width=width, height=height, from_width=facts.width, from_height=facts.height))
        self.allow_odd_size(context, values, width, height)
        square = values["mode"] in UPSCALING and values["size"] == "height"
        aspect = facts.pixel_aspect
        values["output_size"] = f"{width}x{height}"
        values["output_aspect"] = "1:1" if square else f"{aspect.numerator}:{aspect.denominator}"

    def command(self, values: dict, input_path: str, video: Path, python: str,
                folder: Path) -> list[str]:
        return [python, "-u", str(SCRIPT), "--progress-json",
                "--input", input_path, "--output", str(video),
                "--size", values["output_size"], "--aspect", values["output_aspect"],
                "--quality", self.quality_level(values), "--strength", f"{values['strength']:g}",
                "--ffmpeg", tools.resolve("ffmpeg") or "ffmpeg",
                "--ffprobe", tools.resolve("ffprobe") or "ffprobe",
                "--encoder", *encoding.ffmpeg_args(values, values[f"{values['codec']}_format"])]


TASK_TYPE = RTXVSRTask
