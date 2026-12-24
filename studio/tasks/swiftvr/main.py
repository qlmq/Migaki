"""Super-resolution with SwiftVR (its own ``scripts/inference.py`` in its own venv).

Made for the version of SwiftVR with the app's options (README, Super-resolution; 5bfc0b6,
2026-12-22: 16 GB GPUs, every frame and the input's size kept; the encoder options,
``--progress-json`` and the cancel, as RelayVSR's and ReCaVSR's: their ``encoding.py``,
``writer.py``, ``progress.py`` and ``color.py`` are the same files); updated for cb0243d
(--height, and --dit-linear int8 and --decoder-fusion, which change the output slightly).
Started as ``python
-u scripts/inference.py --progress-json --input ... --output <task folder>\\engine.mp4
--checkpoint <folder>\\checkpoints ...`` in its folder, with the folder on PYTHONPATH (its
README installs it with ``pip install -e .``; the venv here does not), then the input's
audio is added (``taskkit.engine``). Every option is passed, so the output does not change
when SwiftVR's defaults do.

Progress (``@@progress`` JSON, one event per clip) and cancel (``cancel`` on stdin, exit
code 130) follow FlashVSR+'s agreement: ``json_progress``. The output has every frame of
the input, at a height (the width from the display aspect ratio, even), at the input's size
times the scale, or at the width and height given (the input is stretched to them). An
output with an odd side is written 4:4:4 (``prepare``).

The built-in presets are named like the other engines': FHD and 4K differ in the height,
Balanced is INT8 linear layers with the fused decoder upsampling (clips about 45% faster;
no Performance: nothing else was worth it). The encoding and the audio are
not part of them. torch.compile goes with neither INT8 (hidden then) nor, on SwiftVR's
venv today, a PC without Microsoft's C++ compiler.
Wrong options, missing weights and an encoder that cannot open end it before the model
loads, with the reason on stderr's last line.

The model weights are under the SwiftVR Research License (non-commercial research and
personal non-commercial research; see checkpoints\\LICENSE).

Left out: --png, --fps, --device, --quiet, --vae-budget, --dit-token-chunk and
--dit-offload-blocks (memory only: the result is the same; SwiftVR's defaults fit 1080p and
4K in 16 GB, 4K also with the NVENC UHQ presets since c538fb6 keeps 10 DiT blocks in CPU
memory above 1080p).
"""

from __future__ import annotations

from pathlib import Path

from studio import media
from studio.taskkit import encoding, engine, params
from studio.taskkit.base import RunContext

ENGINE = engine.EngineTools(
    "swiftvr", "SwiftVR", "scripts\\inference.py",
    "The SwiftVR folder (the one with scripts\\inference.py and checkpoints)",
    "SwiftVR's Python (empty: .venv\\Scripts\\python.exe in the SwiftVR folder)")

BACKENDS = ["sdpa", "flash_attn_2", "flash_attn_3", "sageattention", "xformers"]
CODEC_DESCRIPTION = (
    "The nvenc encoders run on the GPU, the libx264, libx265 and libsvtav1 ones on the CPU; ffv1 "
    "is lossless. SwiftVR makes about 10 (Quality) to 18 (Balanced) frames a second at 1080p: a "
    "slow CPU encoder (libx265 or libsvtav1 at a slow preset) holds it back")

# English texts; the folder's translations/ja.json translates them. Defaults are
# SwiftVR's command line's.
PARAMETERS = engine.EngineTask.with_audio([
    {"name": "size", "type": "choice", "group": "Upscaling", "label": "Output size",
     "default": "factor",
     "choices": [{"value": "height", "label": "Height"},
                 {"value": "factor", "label": "A multiple of the input"},
                 {"value": "resolution", "label": "Width and height"}]},
    {"name": "upscale", "type": "int", "group": "Upscaling", "label": "Scale", "default": 4,
     "min": 1, "max": 8, "enabled_if": {"size": "factor"}},
    {"name": "width", "type": "int", "group": "Upscaling", "label": "Width", "default": 3840,
     "min": 16, "max": 16384, "enabled_if": {"size": "resolution"},
     "description": "The input is stretched to this size when its shape differs"},
    {"name": "height", "type": "int", "group": "Upscaling", "label": "Height", "default": 2160,
     "min": 16, "max": 16384, "enabled_if": {"size": ["height", "resolution"]},
     "description": "For Height alone, the width follows the input's display aspect ratio "
                    "(an even number)"},
    {"name": "clip_len", "type": "int", "group": "Upscaling", "label": "Clip length",
     "default": 24, "min": 4, "max": 1024, "step": 4,
     "description": "Frames restored together (a multiple of 4)"},
    {"name": "dit_overlap", "type": "int", "group": "Upscaling", "label": "Clip overlap",
     "default": 0, "min": 0, "max": 64,
     "description": "Latent frames shared by neighbouring clips and blended"},
    {"name": "dtype", "type": "choice", "group": "Precision", "label": "Data type",
     "default": "bfloat16",
     "choices": [{"value": "bfloat16", "label": "bfloat16"},
                 {"value": "float16", "label": "float16"},
                 {"value": "float32", "label": "float32"}]},
    engine.precision("dit_linear", "Linear layers",
                     "int8: the model about twice as fast and 4 GiB less GPU memory; the output "
                     "changes slightly. Needs Triton (triton-windows) in SwiftVR's venv"),
    {"name": "decoder_fusion", "type": "bool", "group": "Precision",
     "label": "Fused decoder upsampling", "default": False,
     "description": "Decodes 20-35% faster with the same formula; the output differs by "
                    "rounding"},
    {"name": "attention", "type": "choice", "group": "Speed", "label": "Attention",
     "default": "auto",
     "description": "Automatic picks the fastest one installed; the others than SDPA need "
                    "their package in SwiftVR's venv",
     "choices": [{"value": "auto", "label": "Automatic"},
                 *({"value": b, "label": b} for b in BACKENDS)]},
    {"name": "torch_compile", "type": "bool", "group": "Speed", "label": "torch.compile",
     "default": False, "enabled_if": {"dit_linear": "bf16"},
     "description": "Needs Triton (triton-windows) in SwiftVR's venv and Microsoft's C++ "
                    "compiler; minutes at each new size. Not with int8"},
    {"name": "queue_size", "type": "int", "group": "Speed", "label": "Queue length",
     "default": 3, "min": 1, "max": 64,
     "description": "Clips waiting between reading, the GPU and writing"},
    *encoding.codec_parameters(description=CODEC_DESCRIPTION),
])

# The output settings before the shared encoding (2026-12-22): x265 only.
OLD_OUTPUT = ("quality", "chroma", "x265_preset")


def translatable_strings() -> set[str]:
    """English texts held as data (for the translation check)."""
    return engine.parameter_strings(PARAMETERS, PRESETS)


BALANCED = {"dit_linear": "int8", "decoder_fusion": True}
# Changes from the defaults above (2026-12-22: Quality and Balanced only).
PRESETS = {
    "FHD: Quality": {"size": "height", "height": 1080},
    "FHD: Balanced": {"size": "height", "height": 1080, **BALANCED},
    "4K: Quality": {"size": "height", "height": 2160},
    "4K: Balanced": {"size": "height", "height": 2160, **BALANCED},
}


def output_size(facts: media.VideoFacts, values: dict) -> tuple[int, int]:
    """(width, height) as SwiftVR makes it: from the height, the input's times the scale, or
    as given."""
    if values["size"] == "height":
        return media.size_for_height(facts, values["height"])
    if values["size"] == "resolution":
        return values["width"], values["height"]
    return facts.width * values["upscale"], facts.height * values["upscale"]


class SwiftVRTask(engine.EngineTask):
    label = "SwiftVR"
    description = "Restores and upscales the video with SwiftVR (one step, real time on fast GPUs)"
    engine = ENGINE
    required_tools = ENGINE.required()
    parameters = PARAMETERS
    json_progress = True
    built_in = PRESETS
    default_preset = "4K: Balanced"
    default_encoding = "H.264 x264"
    memory = (15, 17)       # (from its GPU memory and the blocks it keeps in RAM)

    def upgrade_values(self, values: dict) -> dict:
        """Values saved with SwiftVR's own x265 settings: the encoding of a new task. Before
        cb0243d's presets: the original output (bf16, no fusion; a new task's preset is
        Balanced), and no preset for the built-in Default."""
        values = super().upgrade_values(values)
        if "dit_linear" not in values and "clip_len" in values:
            values = {**values, "dit_linear": "bf16", "decoder_fusion": False}
        if values.get(params.PRESET_KEY) == engine.DEFAULT_PRESET:
            values = {**values, params.PRESET_KEY: ""}
        if not any(name in values for name in OLD_OUTPUT):
            return values
        return {k: v for k, v in values.items() if k not in OLD_OUTPUT}

    def problems(self, values: dict) -> list[str]:
        found = super().problems(values)
        if self.full_values(values)["clip_len"] % 4:
            found.append(self.tr("The clip length must be a multiple of 4"))
        return found

    def summary_parts(self, values: dict) -> list[str]:
        size = {"height": f"{values['height']}p", "resolution": f"{values['width']}x{values['height']}"
                }.get(values["size"], f"×{values['upscale']}")
        return [size, self.encoding_name(values)]

    def command(self, values: dict, input_path: str, video: Path, python: str,
                folder: Path) -> list[str]:
        args = [python, "-u", str(Path("scripts") / "inference.py"), "--progress-json",
                "--input", input_path, "--output", str(video),
                "--checkpoint", str(folder / "checkpoints")]
        if values["size"] == "height":
            args += ["--height", str(values["height"])]
        elif values["size"] == "resolution":
            args += ["--resolution", f"{values['width']}x{values['height']}"]
        else:
            args += ["--upscale", str(values["upscale"])]
        args += ["--clip-len", str(values["clip_len"]), "--dit-overlap", str(values["dit_overlap"]),
                 "--queue-size", str(values["queue_size"]),
                 "--attention_backend", values["attention"], "--dtype", values["dtype"],
                 "--dit-linear", values["dit_linear"],
                 "--decoder-fusion" if values["decoder_fusion"] else "--no-decoder-fusion"]
        if params.applies(self.by_name["torch_compile"], values) and values["torch_compile"]:
            args.append("--torch_compile")
        return args + encoding.codec_args(values)

    def environment(self, folder: Path) -> dict[str, str]:
        return {"PYTHONPATH": str(folder)}

    def read_line(self, line: str, context: RunContext, state: dict) -> bool:
        # Besides "frames N/M", a line per clip from the GPU stage: logged now and then.
        return super().read_line(line, context, state) or line.lstrip().startswith("[gpu] ")

    def prepare(self, context: RunContext, values: dict, folder: Path, state: dict) -> None:
        facts = media.probe_video(str(context.input))
        if facts is None:
            return                     # SwiftVR says what is wrong with it
        self.allow_odd_size(context, values, *output_size(facts, values))


TASK_TYPE = SwiftVRTask
