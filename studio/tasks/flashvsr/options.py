"""Option schema of FlashVSR+'s ``inference.run_stream`` as seen by the app.

One table drives the settings form, the conversion to command-line arguments,
enable/disable rules and preset diffs. It mirrors the CLI parser without
importing it (that would load torch); ``check_options.py`` in this folder,
run with FlashVSR+'s Python, verifies the two stay in sync.

The app decides where the output goes, so the output folder / file name /
path options and --benchmark are not offered (``to_args`` passes --output).
``tr`` is this task folder's translator. No Qt and no studio imports, so
FlashVSR+'s Python can load it.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from html import escape as _escape
from typing import Any, Callable

from .text import tr

SPLIT_LABELS = {"none": "None", "tile": "Tiles", "full_frame": "Full frame"}

# Shared wording of the tooltips' impact lines (each is also a translation key).
SAME = "Bit-identical"
NO_CHANGE = "No change"
NOT_MEASURED = "Not measured"
NEGLIGIBLE = "Negligible"
IMPACTS = (("quality", "Quality"), ("speed", "Speed"), ("vram", "VRAM"), ("ram", "RAM"))


@dataclass(frozen=True)
class Option:
    key: str                    # argparse dest (or a GUI-only key)
    label: str                  # English; translated with tr when shown
    group: str
    kind: str                   # bool | int | float | str | choice | dir | file
    default: Any = None         # the CLI default; None = argument not passed
    flag: str = ""
    choices: tuple | Callable[[dict], tuple] = ()
    choice_labels: dict = field(default_factory=dict)
    nullable: bool = False      # None is a valid value (left to the CLI)
    placeholder: str | Callable[[dict], str] = ""   # text shown for None
    negatable: bool = False     # BooleanOptionalAction: --x / --no-x
    # Tooltip: what it does, then the change in output quality, speed, VRAM and
    # RAM against the default (measured values where there are any), then
    # what it needs. Impact lines left empty are not shown.
    description: str = ""
    quality: str = ""
    speed: str = ""
    vram: str = ""
    ram: str = ""
    requires: str = ""
    cli: str = ""               # command-line text shown when it is not just the flag
    enabled: Callable[[dict], bool] | None = None
    resets: tuple = ()          # options put back to their default when this one changes

    def choices_for(self, values: dict) -> tuple:
        return self.choices(values) if callable(self.choices) else self.choices

    def is_enabled(self, values: dict) -> bool:
        return self.enabled is None or bool(self.enabled(values))

    def cli_text(self) -> str:
        if self.cli:
            return self.cli
        if self.negatable:
            return f"{self.flag} / --no-{self.flag[2:]}"
        return self.flag


def escape(text: str) -> str:
    return _escape(text, quote=False)


def tooltip(option: Option) -> str:
    """Rich-text tooltip: CLI option, description, impact lines, requirements."""
    cli = option.cli_text()
    parts = [f"<b>{escape(cli)}</b>"] if cli else []
    if option.description:
        parts.append(f"<p>{escape(tr(option.description))}</p>")
    rows = "".join(
        f"<tr><td style='padding-right:10px'><b>{escape(tr(caption))}</b></td>"
        f"<td>{escape(tr(getattr(option, key)))}</td></tr>"
        for key, caption in IMPACTS if getattr(option, key))
    if rows:
        parts.append(f"<table cellspacing=0 cellpadding=1>{rows}</table>")
    if option.requires:
        parts.append(f"<p><b>{escape(tr('Requires'))}</b>: {escape(tr(option.requires))}</p>")
    return "<qt>" + "".join(parts) + "</qt>"


def _split(values: dict) -> str:
    return values.get("split", "none")


def _tiled(values: dict) -> bool:
    return _split(values) != "none"


def _plain_decoder(values: dict) -> bool:
    """Without a decoder kernel (with one, FlashVSR+ ignores the Tiny Decoder's own options)."""
    return values.get("decoder_kernel", "none") == "none"


def _original_dit(values: dict) -> bool:
    """With the original's DiT. Quantized or in FP16 its blocks run on FlashVSR+'s own kernels,
    which always deduplicate the prompt (the option is then ignored, with a warning)."""
    return values.get("dit_quant", "none") == "none" and values.get("dit_dtype", "bf16") == "bf16"


# What FlashVSR+ takes when these are not given, by the other options.
AUTOMATIC: dict[str, Callable[[dict], int]] = {
    "decoder_tile_height": lambda v: 1152 if _plain_decoder(v) else 0,
    "decoder_tile_width": lambda v: 2048 if _plain_decoder(v) else 0,
    "ffn_chunk_tokens": lambda v: 32768 if _split(v) == "full_frame" else 0,
}


def _automatic(key: str) -> Callable[[dict], str]:
    return lambda values: tr("Automatic ({value})").format(value=AUTOMATIC[key](values))


# Group titles, in display order (every group starts expanded).
GROUPS = (
    "Output size",
    "Model",
    "Speed & precision",
    "Color correction",
    "Frame split",
    "Memory",
    "Attention range",
    "Temporal",
    "Advanced",
)

OPTIONS: tuple[Option, ...] = (
    # -- output ---------------------------------------------------------------
    Option("height", "Height", "Output size", "int", None, "--height", nullable=True,
           placeholder="Automatic (from the width and aspect ratio)",
           description="Output height. With only the height or the width given, the other "
                       "follows the input's aspect ratio (rounded to a multiple of 8). Without "
                       "a frame split, a size that is not a multiple of 128 is processed at the "
                       "next larger multiple and shrunk at the end.",
           quality="Larger outputs are upscaled further",
           speed="Roughly proportional to the output pixels",
           vram="Grows with the output size (4K needs a frame split on 16 GB)",
           ram="Grows with the output size"),
    Option("width", "Width", "Output size", "int", None, "--width", nullable=True,
           placeholder="Automatic (from the height and aspect ratio)",
           description="Output width; see Height."),
    Option("max_frames", "Max frames", "Output size", "int", None, "--max-frames", nullable=True,
           placeholder="All",
           description="Process at most this many input frames."),
    # -- model ----------------------------------------------------------------
    Option("mode", "Mode", "Model", "choice", "turbo", "--mode",
           choices=("turbo", "base", "v1"),
           description="Model variant: turbo (the default), base or v1."),
    Option("ckpt_dir", "Checkpoint folder", "Model", "dir", None, "--ckpt-dir", nullable=True,
           placeholder="(the mode's default)",
           description="Checkpoint folder; overrides the selected mode's default."),
    Option("seed", "Seed", "Model", "int", 1, "--seed",
           description="Latent initialization seed.",
           quality="Another seed gives slightly different details",
           speed=NO_CHANGE, vram=NO_CHANGE, ram=NO_CHANGE),
    Option("input_depth", "Input bit depth", "Model", "choice", "8", "--input-depth",
           choices=("auto", "8", "16"),
           choice_labels={"auto": "auto (16 for 10-bit or higher)", "8": "8-bit (original)",
                          "16": "16-bit"},
           description="Precision of the decoded input. 8: 8-bit RGB (original). 16: 16-bit "
                       "RGB resized in float. auto: 16 for sources above 8 bits, else 8.",
           quality="16: keeps the gradations of 10/12-bit sources",
           speed="16: input decoding about 7% slower (a small part of the total)",
           vram=NEGLIGIBLE, ram="16: the buffered input frames take twice the memory"),
    # -- speed & precision ----------------------------------------------------
    Option("dit_dtype", "DiT precision", "Speed & precision", "choice", "bf16", "--dit-dtype",
           choices=("fp16", "bf16"),
           choice_labels={"fp16": "fp16", "bf16": "bf16 (original)"},
           description="Working precision of the DiT. fp16 runs its blocks on FlashVSR+'s own "
                       "kernels; with DiT quantization, which does so too, the two differ "
                       "little. Without a decoder kernel the Tiny Decoder has it too.",
           quality="vs an FP32 DiT: fp16 58.3 dB, bf16 43.2 dB",
           speed="fp16: 4K Quality about 58% faster; with DiT quantization about the same",
           vram=NOT_MEASURED, ram=NO_CHANGE,
           requires="fp16: RTX 30 or newer"),
    Option("dit_quant", "DiT quantization", "Speed & precision", "choice", "none",
           "--dit-quant", choices=("none", "int8", "w4a4"),
           choice_labels={"none": "none (original)", "int8": "INT8", "w4a4": "W4A4 (INT4)"},
           description="Run the DiT's blocks on FlashVSR+'s own kernels, their 240 large Linear "
                       "layers as quantized matrix multiplications. int8: INT8 weights and "
                       "activations; w4a4: INT4 ones (visibly noisier).",
           quality="vs an FP32 DiT, with DiT precision fp16: int8 50.0 dB, w4a4 30.5 dB",
           speed="The matrix multiplications vs fp16: int8 1.8 times, w4a4 2.9 times as fast",
           vram="At least 1.2 GiB less", ram=NO_CHANGE,
           requires="RTX 30 or newer"),
    Option("attn_kernel", "Attention kernel", "Speed & precision", "choice", "auto",
           "--attn-kernel",
           choices=("auto", "sdpa", "block_sparse", "triton_block_sparse", "fp16_block_sparse",
                    "int8_block_sparse"),
           description="Stream attention backend. int8_block_sparse computes in INT8 and keeps "
                       "the KV caches in INT8 too (in an fp16 DiT the Q, K, V and output layers "
                       "run in INT8 as well); fp16_block_sparse is what auto picks with the DiT "
                       "in fp16.",
           quality="Error vs FP32: fp16_block_sparse 0.0012-0.0016, block_sparse "
                   "0.0014-0.0018, int8_block_sparse 0.008-0.012",
           speed="Attention vs block_sparse: int8_block_sparse 3.2 times as fast, "
                 "fp16_block_sparse 1.6 times",
           vram=NOT_MEASURED, ram="int8_block_sparse: half for the KV caches",
           requires="int8_block_sparse and fp16_block_sparse: RTX 30 or newer; "
                    "fp16_block_sparse: also DiT precision fp16"),
    Option("decoder_kernel", "Decoder kernel", "Speed & precision", "choice", "none",
           "--decoder-kernel", choices=("none", "fp16", "int8"),
           choice_labels={"none": "none (original)", "fp16": "fp16", "int8": "int8"},
           description="Run the Tiny Decoder on FlashVSR+'s own convolution kernels, made from "
                       "its FP32 weights; a frame of any size in one piece (no sub-tiles).",
           quality="vs an FP32 decode: fp16 64.1 dB, int8 45.0 dB, none 51.8 dB",
           speed="Decoder: fp16 about 3.6 times, int8 about 5.9 times as fast",
           vram="Less: about 1 GiB of workspace, also at 4K", ram=NO_CHANGE,
           requires="RTX 30 or newer"),
    Option("lq_proj_dtype", "LQ projection precision", "Speed & precision", "choice", "bf16",
           "--lq-proj-dtype", choices=("fp16", "bf16", "int8", "int4"),
           choice_labels={"fp16": "fp16", "bf16": "bf16 (original)", "int8": "int8",
                          "int4": "int4 (W4A4)"},
           description="Precision of the LQ projection (the input-side convolutions). All but "
                       "bf16 run on FlashVSR+'s own convolution kernels and take the input "
                       "pixels without rounding them to bf16.",
           quality="Error vs FP32: fp16 0.0004, int8 0.01, int4 0.04-0.07",
           speed="The projection vs bf16: fp16 2.4 times, int8 4 times, int4 6 times as fast",
           vram=NEGLIGIBLE, ram=NO_CHANGE,
           requires="fp16, int8 and int4: RTX 30 or newer"),
    # -- color correction -----------------------------------------------------
    Option("color_correction", "Color correction", "Color correction", "bool", False, "--cf",
           negatable=True, cli="--cf / --no-color-correction",
           description="Wavelet color correction: pulls the low frequencies (colors) of the "
                       "output toward the input.",
           quality="Colors follow the input", speed="Less than 1% of the processing time",
           vram=NEGLIGIBLE, ram=NO_CHANGE),
    Option("color_correction_levels", "Wavelet levels", "Color correction", "int", 5,
           "--color-correction-levels", enabled=lambda v: v.get("color_correction"),
           description="Number of wavelet levels; frequencies below the finest of them are "
                       "taken from the input.",
           quality="Changes which details are corrected", speed=NEGLIGIBLE, vram=NEGLIGIBLE,
           ram=NO_CHANGE),
    Option("color_correction_chunk_size", "Chunk size (no split)", "Color correction", "int",
           16, "--color-correction-chunk-size",
           enabled=lambda v: v.get("color_correction") and _split(v) == "none",
           description="Frames per color-correction chunk without a frame split.",
           quality=SAME, speed=NEGLIGIBLE, vram="Larger takes more", ram=NO_CHANGE),
    Option("color_correction_batch", "Batch size (split)", "Color correction", "int", 4,
           "--color-correction-batch",
           enabled=lambda v: v.get("color_correction") and _tiled(v),
           description="Frames per GPU batch of the color correction on the merged frames, "
                       "with tiles or full frame.",
           quality=SAME, speed=NEGLIGIBLE, vram="Larger takes more", ram=NO_CHANGE),
    # -- frame split ----------------------------------------------------------
    Option("split", "Split", "Frame split", "choice", "none",
           choices=("none", "tile", "full_frame"), choice_labels=SPLIT_LABELS,
           cli="--tile / --full-frame",
           description="How each frame is processed. None: the whole frame with everything "
                       "on the GPU (original; 4K does not fit in 16 GB). Tiles: overlapping "
                       "tiles blended in memory. Full frame: the whole frame in one piece. "
                       "Both splits keep every layer's KV cache in host RAM between chunks.",
           quality="Full frame: one piece, more coherent; tiles: blended seams (none seen in "
                   "tests)",
           speed="4K: tiles about 4% faster than full frame with W4A4 layers, 1% with INT8",
           vram="Both fit 4K in 16 GB",
           ram="KV caches in RAM"),
    Option("tile_auto", "Automatic tile size", "Frame split", "bool", False, "--tile-auto",
           negatable=True, enabled=lambda v: _split(v) == "tile",
           description="Choose the tile size per video so the fewest pixels are processed "
                       "(overlaps, padding and decoder sub-tiles included): 768x3840 x 3 for "
                       "16:9, 1024x2176 x 3 for 4:3.",
           quality="Slightly different tile layout", speed="4:3: about 10% faster than "
                                                           "fixed 768x3840 strips",
           vram="Up to the max tile pixels", ram=NO_CHANGE),
    Option("tile_max_pixels", "Auto: max tile pixels", "Frame split", "int", 768 * 3840,
           "--tile-max-pixels", enabled=lambda v: _split(v) == "tile" and v.get("tile_auto"),
           description="Largest tile area the automatic size may choose (default 768x3840 = "
                       "2949120).",
           quality=NO_CHANGE, speed="Larger tiles are usually faster",
           vram="Larger tiles take more", ram=NO_CHANGE),
    Option("tile_height", "Tile height", "Frame split", "int", 1152, "--tile-height",
           enabled=lambda v: _split(v) == "tile" and not v.get("tile_auto"),
           description="Tile height in output pixels, a multiple of 128. A tile that covers "
                       "an axis is padded to cover it in one piece.",
           quality="Slightly different tile layout",
           speed="768x3840 was the fastest measured for 16:9",
           vram="Grows with the tile area", ram=NO_CHANGE),
    Option("tile_width", "Tile width", "Frame split", "int", 2048, "--tile-width",
           enabled=lambda v: _split(v) == "tile" and not v.get("tile_auto"),
           description="Tile width in output pixels, a multiple of 128; see Tile height."),
    Option("tile_overlap", "Tile overlap", "Frame split", "int", 32, "--tile-overlap",
           enabled=lambda v: _split(v) == "tile",
           description="Minimum overlap between tiles in pixels, a multiple of 8. Tiles are "
                       "multiples of 128, so the actual overlap is often larger.",
           quality="More overlap blends seams over a wider band",
           speed="More overlap processes more pixels (often no change)",
           vram=NO_CHANGE, ram=NO_CHANGE),
    Option("decoder_tile_height", "Decoder tile height", "Frame split", "int", None,
           "--decoder-tile-height", nullable=True, enabled=_tiled,
           placeholder=_automatic("decoder_tile_height"),
           description="Decode regions taller than this in overlapping sub-tiles to bound the "
                       "decoder's VRAM; a multiple of 128, 0 = no sub-tiles (then the width "
                       "too).",
           quality="Slightly different sub-tile layout",
           speed="Larger sub-tiles were not faster; with a decoder kernel any sub-tiles are "
                 "slower",
           vram="Larger sub-tiles take more (2176x3840: +2.6-3.5 GiB; not with a decoder "
                "kernel)", ram=NO_CHANGE),
    Option("decoder_tile_width", "Decoder tile width", "Frame split", "int", None,
           "--decoder-tile-width", nullable=True, enabled=_tiled,
           placeholder=_automatic("decoder_tile_width"),
           description="Decoder sub-tile width; see Decoder tile height. Without a decoder "
                       "kernel 3840 ran out of VRAM."),
    Option("decoder_tile_overlap", "Decoder tile overlap", "Frame split", "int", 128,
           "--decoder-tile-overlap", enabled=_tiled,
           description="Minimum decoder sub-tile overlap in pixels, a multiple of 8.",
           quality="More overlap blends seams over a wider band",
           speed="More overlap decodes more pixels", vram=NO_CHANGE, ram=NO_CHANGE),
    # -- memory ---------------------------------------------------------------
    Option("kv_prefetch", "KV prefetch", "Memory", "bool", False, "--kv-prefetch",
           negatable=True, enabled=_tiled,
           description="With a frame split, copy the next layer's KV cache to the GPU while "
                       "the current layer computes.",
           quality=SAME,
           speed="4K: a few % faster (Quality less than 1%); FHD: Balanced 1%, Performance 3%. "
                 "Slower when VRAM is tight",
           vram="4K: about 1 GiB more (half of that with int8_block_sparse)", ram=NO_CHANGE),
    Option("decoder_mem_resident", "GPU-resident decoder memory", "Memory", "str", "auto",
           "--decoder-mem-resident", enabled=_tiled,
           description="With a frame split, keep the decoder's temporal memory on the GPU "
                       "between chunks instead of host RAM: of the first N decoder sub-tiles, "
                       "of all, or (auto) of as many as fit while the whole GPU, with the "
                       "encoder, the desktop and other programs, stays below 90% of its memory.",
           quality=SAME,
           speed="All sub-tiles: 4K +2 to 5%, FHD +3 to 4%",
           vram="0.5 GiB per sub-tile with 4K tiles, 0.7 GiB at 4K full frame and FHD; with a "
                "decoder kernel 2.6 GiB (fp16) or 1.3 GiB (int8) for a whole 4K frame. auto "
                "gives it back when the GPU fills up",
           ram="Less by the same amount"),
    Option("ffn_chunk_tokens", "FFN token chunk", "Memory", "int", None, "--ffn-chunk-tokens",
           nullable=True, placeholder=_automatic("ffn_chunk_tokens"),
           description="Run the DiT's FFN in slabs of this many tokens to bound VRAM; 0 = "
                       "whole (original).",
           quality="Identical with DiT quantization or DiT precision fp16; else slabs differ "
                   "slightly (PSNR about 58 dB)",
           speed="Larger slabs are slightly faster (1-3% of the FFN's time)",
           vram="4K full frame: slabs take 2 GiB less (int8: 1 GiB, w4a4: 0.5 GiB)",
           ram=NO_CHANGE),
    Option("decode_every", "Decode every", "Memory", "str", "auto", "--decode-every",
           enabled=lambda v: _split(v) == "none",
           description="Without a frame split, read and decode in segments of this many "
                       "frames (a multiple of 4); auto loads the whole input first.",
           quality=NOT_MEASURED, speed=NOT_MEASURED, vram="Bounded per segment",
           ram="auto holds the whole input (long videos can run out of RAM); 60 keeps it flat"),
    Option("cache_offload_mode", "KV cache offload (no split)", "Memory", "choice", "auto",
           "--cache-offload-mode", choices=("auto", "never", "always"),
           enabled=lambda v: _split(v) == "none",
           description="Without a frame split: whether KV caches stay on the GPU (never) or "
                       "move to host RAM (always); auto decides by size.",
           quality=SAME, speed="always: slower (transfers)", vram="always: less",
           ram="always: more"),
    Option("offload_original_cache", "Offload original-layer cache", "Memory", "bool", False,
           "--offload-original-cache", enabled=lambda v: _split(v) == "none",
           description="Without a frame split, keep the KV caches of the original (sparse) "
                       "attention layers in host RAM.",
           quality=SAME, speed=NOT_MEASURED, vram="Less", ram="More"),
    # -- attention range ------------------------------------------------------
    Option("sparse_topk_ratio", "Sparse top-k ratio", "Attention range", "float", 2.5,
           "--sparse-topk-ratio",
           description="How many key blocks the 5 original (sparse) layers attend to, in "
                       "spatial-grid units.",
           quality="Smaller changes the output (1.5: 40.3 dB vs an FP32 DiT)",
           speed="1.5: 1-2% faster at 4K, 5-7% at FHD",
           vram=NO_CHANGE, ram=NO_CHANGE),
    Option("cross_attn_dedup", "Deduplicate prompt", "Attention range", "bool", False,
           "--cross-attn-dedup", negatable=True, enabled=_original_dit,
           description="Cross-attention attends to each distinct prompt token once: the 451 "
                       "identical padding tokens become one key weighted by their count (64 "
                       "keys instead of 512). DiT quantization and DiT precision fp16 always do "
                       "it.",
           quality="The same math, but rounding differs (as close to an FP32 DiT as without "
                   "it)",
           speed="1-2% faster", vram=NEGLIGIBLE, ram=NO_CHANGE),
    Option("kv_cache_blocks", "KV cache blocks", "Attention range", "int", 3,
           "--kv-cache-blocks",
           description="Temporal KV cache length of the 5 original layers, in 2-frame latent "
                       "blocks.",
           quality="Smaller changes the output (1: 38.5 dB vs an FP32 DiT, no visible "
                   "difference on long videos)",
           speed="1: 3% faster at 4K, 4-5% at FHD", vram=NO_CHANGE,
           ram="1: about 3 GiB less (half of that with int8_block_sparse)"),
    # -- temporal -------------------------------------------------------------
    Option("temporal_compression", "Temporal compression", "Temporal", "choice", 4,
           "--temporal-compression", choices=(4, 2, 1),
           description="Input frames per latent frame; 2 or 1 for large motion.",
           quality="Lower handles large motion better",
           speed="Lower is slower (more latent frames)", vram="Lower takes more",
           ram="Lower takes more"),
    Option("temporal_merge", "Merge", "Temporal", "choice", "gaussian", "--temporal-merge",
           choices=("gaussian", "first"),
           enabled=lambda v: v.get("temporal_compression", 4) != 4,
           description="How the repeated frames of compression 2 or 1 are merged.",
           quality="gaussian averages the repeats; first takes the first",
           speed=NEGLIGIBLE, vram=NO_CHANGE, ram=NO_CHANGE),
    Option("temporal_gaussian_sigma", "Gaussian sigma", "Temporal", "float", 1.0,
           "--temporal-gaussian-sigma",
           enabled=lambda v: v.get("temporal_compression", 4) != 4
           and v.get("temporal_merge", "gaussian") == "gaussian",
           description="Gaussian sigma of the gaussian merge.",
           quality="Larger averages over more frames", speed=NEGLIGIBLE, vram=NO_CHANGE,
           ram=NO_CHANGE),
    # -- advanced -------------------------------------------------------------
    Option("device", "Device", "Advanced", "str", "cuda:0", "--device",
           description="CUDA device used for inference."),
    Option("hardware_profile", "Hardware profile", "Advanced", "choice", "auto",
           "--hardware-profile", choices=("auto", "generic"),
           description="auto enables the optimized kernels; generic forces PyTorch SDPA.",
           quality=NOT_MEASURED, speed="generic: slower", vram=NOT_MEASURED, ram=NO_CHANGE),
    Option("tiny_decoder_mode", "Tiny Decoder mode", "Advanced", "choice", "auto",
           "--tiny-decoder-mode", choices=("auto", "serial", "parallel"),
           enabled=_plain_decoder,
           description="Tiny Decoder execution strategy; serial uses less workspace memory. "
                       "auto is serial with a frame split.",
           quality=SAME, speed=NOT_MEASURED,
           vram="serial: less; parallel ran out of VRAM at 4K", ram=NO_CHANGE),
    Option("tiny_decoder_channels_last", "Channels-last decoder", "Advanced", "bool", True,
           "--tiny-decoder-channels-last", negatable=True, enabled=_plain_decoder,
           description="Store the Tiny Decoder's convolutions in channels-last layout.",
           quality=NOT_MEASURED, speed=NOT_MEASURED, vram=NOT_MEASURED, ram=NO_CHANGE),
    Option("extra_args", "Extra arguments", "Advanced", "str", "",
           placeholder="Free text (appended as is)",
           description="Arguments appended to the end of the command line as they are."),
)

OPTION_BY_KEY = {option.key: option for option in OPTIONS}

# FlashVSR+'s options until 2026-12-25; ``upgraded`` reads them.
REMOVED = ("decoder_tensorrt", "decoder_int8", "decoder_int8_all", "decoder_fusion",
           "decoder_dtype", "fast_norm", "pin_host_memory", "kv_resident_layers",
           "sliding_local_range")


def default_values() -> dict:
    return {option.key: option.default for option in OPTIONS}


def upgraded(values: dict) -> dict:
    """Values of an earlier version in today's options: what comes closest where FlashVSR+
    no longer has the same (the other values stay, so this is not today's preset)."""
    values = dict(values)
    if values.pop("serial_tiny_decoder", False) is True:    # until 2026-12-22, a shorthand
        values["tiny_decoder_mode"] = "serial"
    old = {key: values.pop(key) for key in REMOVED if key in values}
    if not old:
        return values
    if old.get("decoder_tensorrt") and (old.get("decoder_int8") or old.get("decoder_int8_all")):
        kernel = "int8"
    elif old.get("decoder_tensorrt") or old.get("decoder_fusion") \
            or old.get("decoder_dtype") == "fp16":
        kernel = "fp16"
    else:
        kernel = "none"
    values = {"decoder_kernel": kernel, "dit_dtype": "bf16", **values}
    # Its defaults then; given to a decoder kernel they would cut the frame for nothing.
    for key, size in (("decoder_tile_height", 1152), ("decoder_tile_width", 2048)):
        if values.get(key) == size:
            values[key] = None
    for key, was, now in (("attn_kernel", "sage_block_sparse", "int8_block_sparse"),
                          ("attn_kernel", "sol_attn", "auto"), ("dit_quant", "fp8", "int8")):
        if values.get(key) == was:
            values[key] = now
    return values


def saved_value_problems(values: dict, keys=None) -> list[str]:
    """Why ``values`` saved in a state file cannot be used by this version:
    unknown options (``keys`` limits the allowed ones), wrong types and
    choices that are not offered. Older ones go through ``upgraded`` first."""
    if not isinstance(values, dict):
        return [tr("The settings are not a dictionary")]
    allowed = OPTION_BY_KEY if keys is None else keys
    context = default_values()
    context.update({k: v for k, v in values.items() if k in OPTION_BY_KEY})
    problems = []
    for key, value in values.items():
        if key not in allowed:
            problems.append(tr("Unknown option {key}").format(key=key))
            continue
        option = OPTION_BY_KEY[key]
        if value is None and (option.nullable or option.default is None):
            continue
        kind = option.kind
        if kind == "bool":
            ok = isinstance(value, bool)
        elif kind == "int":
            ok = isinstance(value, int) and not isinstance(value, bool)
        elif kind == "float":
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        elif kind == "choice":
            ok = value in option.choices_for(context)
        else:
            ok = isinstance(value, str)
        if not ok:
            problems.append(tr("{key}: value {value} is not allowed").format(key=key, value=repr(value)))
    return problems


def sanitize(values: dict) -> dict:
    """Fill missing keys and drop choices that are no longer valid (e.g. an
    NVENC preset after switching to libx265)."""
    for option in OPTIONS:
        values.setdefault(option.key, option.default)
        if option.kind == "choice":
            value = values[option.key]
            if value is not None and value not in option.choices_for(values):
                values[option.key] = option.default
    return values


def _format(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def split_extra(text: str) -> list[str]:
    """Split free-form arguments; Windows paths keep their backslashes."""
    parts = shlex.split(text, posix=False)
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]


def to_args(values: dict, input_path: str, output_path: str | None = None,
            encoder: tuple | list = ()) -> list[str]:
    """Command-line arguments for one job; options left at the CLI default
    (or disabled by other settings) are not passed. Keys that are not
    options (the encoding, the task's preset names) are ignored; ``encoder``: the
    encoding's arguments (encode.py), before the free text."""
    args = ["--input", input_path]
    if output_path:
        args += ["--output", output_path]
    for option in OPTIONS:
        value = values.get(option.key, option.default)
        if option.key in ("split", "extra_args") or not option.is_enabled(values):
            continue
        if value == option.default or (value in (None, "") and option.nullable):
            continue
        if option.kind == "bool":
            if value:
                args.append(option.flag)
            elif option.negatable:
                args.append("--no-" + option.flag[2:])
        else:
            args += [option.flag, _format(value)]
    split = values.get("split", "none")
    if split == "tile":
        args.append("--tile")
    elif split == "full_frame":
        args.append("--full-frame")
    args += encoder
    if values.get("extra_args"):
        args += split_extra(values["extra_args"])
    return args


def validate(values: dict) -> list[str]:
    """Problems that would make run_stream refuse the job."""
    problems = []
    if values.get("height") is None and values.get("width") is None:
        problems.append(tr("Set the height or the width"))
    if values.get("attn_kernel") == "fp16_block_sparse" and values.get("dit_dtype") != "fp16":
        problems.append(tr("The attention kernel fp16_block_sparse needs the DiT precision fp16"))
    if _tiled(values):
        height, width = (AUTOMATIC[key](values) if values.get(key) is None else values[key]
                         for key in ("decoder_tile_height", "decoder_tile_width"))
        if (height == 0) != (width == 0):       # FlashVSR+ refuses it
            problems.append(tr("Set both the decoder tile height and width, or both to 0"))
    if values.get("extra_args"):
        try:
            split_extra(values["extra_args"])
        except ValueError as error:
            problems.append(tr("Cannot parse the extra arguments: {error}").format(error=error))
    return problems


def diff_from_defaults(values: dict) -> dict:
    return {k: v for k, v in values.items() if k in OPTION_BY_KEY and v != OPTION_BY_KEY[k].default}
