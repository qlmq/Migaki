"""Built-in presets and the preset stores of the FlashVSR+ task.

The built-in processing presets and ``PresetStore``. The user's processing
presets are kept in ``data/tasks/flashvsr/presets.json`` (built-ins come from
the code). A file this version cannot use
is set aside and reported at start-up. The encoding presets are the app's
shared ones (2026-12-21, ``taskkit.encode_presets``).
"""

from __future__ import annotations

import json
from pathlib import Path

from studio.data_files import set_aside, write_json
from studio.paths import task_data_dir

from .options import default_values, diff_from_defaults, sanitize, saved_value_problems
from .text import tr

TYPE_ID = "flashvsr"


def _saved_values(values: dict, defaults: dict | None, keys=None) -> dict:
    """Values stored as differences from ``defaults``, those of the version
    that saved them, as differences from today's: an option left at a default
    that has changed since keeps the value it had."""
    today = default_values()
    changed = {key: value for key, value in (defaults or {}).items()
               if key in today and value != today[key] and (keys is None or key in keys)}
    return {**changed, **values}


# ---------------------------------------------------------------------------
# Presets: stored as differences from the CLI defaults (saved along with
# them, see _saved_values). They hold every option but the encoder's, which
# has the app's shared encoding presets, chosen and applied independently.
# ---------------------------------------------------------------------------

# The CLI defaults match the original FlashVSR+. "Quality" presets add only
# what never degrades the output (4K in one piece with --full-frame: about
# 12 GiB of GPU memory with AV1 NVENC, 28 GiB of RAM), the
# fused / FP16 Tiny Decoder and FP16 LQ projection (closer to FP32 than the
# original BF16) and 16-bit input for 10/12-bit sources. "Performance" presets add the
# options that trade a little accuracy for speed: fast-norm, INT8 DiT layers,
# the TensorRT decoder with INT8 MemBlocks (falls back to PyTorch without
# tensorrt) and INT8 LQ projection convolutions.
_LOSSLESS = {"color_correction": True, "input_depth": "auto",
             "decoder_fusion": True, "decoder_dtype": "fp16", "lq_proj_dtype": "fp16"}
_PERFORMANCE = {"fast_norm": True, "dit_quant": "int8", "decoder_tensorrt": True,
                "decoder_int8": True, "lq_proj_dtype": "int8",
                "attn_kernel": "sage_block_sparse", "kv_cache_blocks": 1}
# "Balanced" (between the two): the Performance options that cost the least
# accuracy for their speed; at 4K with the whole frame in one piece (no tiles;
# more coherent, about 8% slower than tiles) and with KV prefetch (6% faster;
# 13.6 GiB of GPU memory with AV1 NVENC. Not in "4K: Quality": 2-3% for
# 14.1 GiB). Left out: fast-norm (PSNR 46 dB for 6-7%), INT8 LQ projection
# (48.5 dB for 7-8%) and the shorter KV cache.
_BALANCED = {"dit_quant": "int8", "decoder_tensorrt": True, "decoder_int8": True,
             "attn_kernel": "sage_block_sparse"}
# "Fastest": everything that makes it faster, whatever it costs in quality
# (all of it visible): W4A4 DiT layers, every decoder convolution in INT8 and
# a smaller top-k budget for the 5 sparse attention layers and the prompt's
# padding tokens attended to as one in cross-attention, and W4A4 LQ
# projection convolutions.
_FASTEST = {**_PERFORMANCE, "dit_quant": "w4a4", "decoder_int8_all": True,
            "sparse_topk_ratio": 1.5, "cross_attn_dedup": True, "lq_proj_dtype": "int4"}
_FULL_FRAME_4K = {"height": 2160, "split": "full_frame"}
# Tile size chosen per video for the fewest processed pixels (at most
# 768x3840): 3 full-width 768-row tiles for 16:9, the fastest measured layout
# (RTX 4070 Ti Super); 3 tiles of 1024x2176 for 4:3, ~10% faster than
# 2944x768 strips. 768x3840 stays as the fixed size when auto is switched off.
# KV prefetch fits in VRAM with them (~2-3% faster). No GPU-resident KV
# layers: 4 of them ran out of VRAM on long videos.
_TILES_4K = {"height": 2160, "split": "tile", "tile_auto": True,
             "tile_height": 768, "tile_width": 3840, "kv_prefetch": True}
# FHD: Quality runs without tiles at a multiple of 128 (2048x1152) and shrinks
# to 1080 at the end; decode every 60 latents keeps the RAM flat on long videos.
# Balanced takes the whole frame in one piece and Performance one default
# 1152x2048 tile (both pad 1080 to 1152 internally, no final shrink); both keep
# every layer's KV cache in pinned RAM and need no decode-every.
_FHD = {"height": 1080, "decode_every": "60"}
_FULL_FRAME_FHD = {"height": 1080, "split": "full_frame"}
_TILES_FHD = {"height": 1080, "split": "tile"}
# No preset sets --decoder-mem-resident: its default (auto) keeps as much of the
# decoder's temporal memory on the GPU as the encoder chosen separately leaves
# room for (AV1 NVENC takes 2.2 GiB at 4K, a CPU encoder nothing).

BUILTIN_PRESETS = {
    "4K: Quality": {**_FULL_FRAME_4K, **_LOSSLESS},
    "4K: Balanced": {**_FULL_FRAME_4K, **_LOSSLESS, **_BALANCED, "kv_prefetch": True},
    "4K: Performance": {**_TILES_4K, **_LOSSLESS, **_PERFORMANCE},
    "4K: Fastest": {**_TILES_4K, **_LOSSLESS, **_FASTEST},
    "FHD: Quality": {**_FHD, **_LOSSLESS},
    "FHD: Balanced": {**_FULL_FRAME_FHD, **_LOSSLESS, **_BALANCED},
    "FHD: Performance": {**_TILES_FHD, **_LOSSLESS, **_PERFORMANCE},
    "FHD: Fastest": {**_TILES_FHD, **_LOSSLESS, **_FASTEST},
}


class PresetStore:
    def __init__(self, path: Path | None = None):
        self.keys = tuple(default_values())
        self.builtin = builtin = BUILTIN_PRESETS
        self.path = path or task_data_dir(TYPE_ID) / "presets.json"
        self.presets: dict[str, dict] = {name: dict(values) for name, values in builtin.items()}
        self.default = "4K: Balanced"
        if self.path.exists():
            problems = []
            try:
                data = json.loads(self.path.read_text(encoding="utf-8-sig"))
                # Built-in presets come from the code, so changes to them
                # reach every task; the file holds only the user's own (files
                # written before kept copies of the built-ins: ignored).
                saved = {name: _saved_values(values, data.get("defaults"), self.keys)
                         for name, values in data.get("presets", {}).items()
                         if name not in builtin}
                for name, values in saved.items():
                    problems += [tr("Preset \"{name}\": {problem}").format(name=name, problem=problem)
                                 for problem in saved_value_problems(values, self.keys)]
            except (ValueError, TypeError, AttributeError) as error:
                problems = [tr("Cannot read the file ({error})").format(error=error)]
            if problems:
                more = f" (+{len(problems) - 3})" if len(problems) > 3 else ""
                set_aside(self.path, "; ".join(problems[:3]) + more)
            else:
                self.presets.update({name: dict(values) for name, values in saved.items()})
                self.default = data.get("default", self.default)
        if self.default not in self.presets:
            self.default = next(iter(self.presets))

    def _own(self, values: dict) -> dict:
        return {k: v for k, v in values.items() if k in self.keys}

    def names(self) -> list[str]:
        return list(self.presets)

    def values(self, name: str) -> dict | None:
        """The options as set by preset ``name``."""
        if name not in self.presets:
            return None
        values = default_values()
        values.update(self.presets[name])
        return self._own(sanitize(values))

    def apply(self, name: str, values: dict) -> bool:
        """Overwrite the options in a job's ``values``."""
        preset = self.values(name)
        if preset is None:
            return False
        values.update(preset)
        sanitize(values)
        return True

    def matches(self, name: str, values: dict) -> bool:
        preset = self.values(name)
        return preset is not None and all(values.get(k) == v for k, v in preset.items())

    def put(self, name: str, values: dict) -> None:
        if name in self.builtin:
            raise ValueError(f"built-in preset {name!r} cannot be overwritten")
        self.presets[name] = self._own(diff_from_defaults(values))
        self.save()

    def remove(self, name: str) -> None:
        if name in self.builtin:
            return
        self.presets.pop(name, None)
        if self.default == name:
            self.default = next(iter(self.presets), "")
        self.save()

    def save(self) -> None:
        """Write the default and the user's presets (not the built-ins)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        own = {name: values for name, values in self.presets.items() if name not in self.builtin}
        data = {"default": self.default, "defaults": self._own(default_values()), "presets": own}
        write_json(self.path, data)
