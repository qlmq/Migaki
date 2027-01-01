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

from .options import (
    default_values, diff_from_defaults, sanitize, saved_value_problems, upgraded,
)
from .text import tr

TYPE_ID = "flashvsr"


def _saved_values(values: dict, defaults: dict | None) -> dict:
    """Values stored as differences from ``defaults``, those of the version
    that saved them, as differences from today's: an option left at a default
    that has changed since keeps the value it had, one that FlashVSR+ no longer
    has becomes what replaced it."""
    today = default_values()
    return {key: value for key, value in upgraded({**(defaults or {}), **values}).items()
            if key in values or (key in today and value != today[key])}


# ---------------------------------------------------------------------------
# Presets: stored as differences from the CLI defaults (saved along with
# them, see _saved_values). They hold every option but the encoder's, which
# has the app's shared encoding presets, chosen and applied independently.
# ---------------------------------------------------------------------------

# The CLI defaults match the original FlashVSR+. Decided 2026-12-25 and, with faster
# kernels, 2027-01-01; the speeds, memory and quality of each are in FlashVSR+'s
# docs/performance.md.
_COMMON = {"color_correction": True, "input_depth": "auto"}     # 16 bits for 10/12-bit sources
# "Quality": only what is at least as close to an FP32 run as the original BF16. No KV
# prefetch at 4K: less than 1% for 1.2 GiB of GPU memory.
_QUALITY = {**_COMMON, "dit_dtype": "fp16", "decoder_kernel": "fp16", "lq_proj_dtype": "fp16"}
# "Balanced": INT8 for everything it can be used for, still closer to FP32 than the original
# (the DiT stays in FP16 between its INT8 layers). The deduplicated prompt is not passed: the
# DiT's kernels always do it (options.py). It stays set, so that the tasks saved and the files
# made while it was passed (until 2027-01-01) still have this preset's settings.
_BALANCED = {**_COMMON, "dit_dtype": "fp16", "dit_quant": "int8",
             "attn_kernel": "int8_block_sparse", "decoder_kernel": "int8",
             "lq_proj_dtype": "int8", "kv_prefetch": True, "cross_attn_dedup": True}
# "Performance": a little rougher (thin lines and patterns): INT4 for the DiT and the LQ
# projection, a shorter KV cache and a smaller top-k budget for the 5 sparse attention
# layers.
_PERFORMANCE = {**_BALANCED, "dit_quant": "w4a4", "lq_proj_dtype": "int4",
                "kv_cache_blocks": 1, "sparse_topk_ratio": 1.5}
_FULL_FRAME_4K = {"height": 2160, "split": "full_frame"}
# Tile size chosen per video for the fewest processed pixels (at most
# 768x3840): 3 full-width 768-row tiles for 16:9, the fastest measured layout
# (RTX 4070 Ti Super); 3 tiles of 1024x2176 for 4:3, ~10% faster than
# 2944x768 strips. 768x3840 stays as the fixed size when auto is switched off.
# Only with W4A4 layers are tiles faster than the whole frame (4%; INT8: 1%).
_TILES_4K = {"height": 2160, "split": "tile", "tile_auto": True,
             "tile_height": 768, "tile_width": 3840}
# FHD: Quality runs without a split at a multiple of 128 (2048x1152) and shrinks
# to 1080 at the end; decode every 60 latents keeps the RAM flat on long videos.
# The others take the whole frame in one piece (1080 padded to 1152, no final shrink)
# and need no decode-every.
_FHD = {"height": 1080, "decode_every": "60"}
_FULL_FRAME_FHD = {"height": 1080, "split": "full_frame"}
# No preset sets --decoder-mem-resident: its default (auto) keeps as much of the
# decoder's temporal memory on the GPU as the encoder chosen separately leaves
# room for (AV1 NVENC takes 2.2 GiB at 4K, a CPU encoder nothing).

BUILTIN_PRESETS = {
    "4K: Quality": {**_FULL_FRAME_4K, **_QUALITY},
    "4K: Balanced": {**_FULL_FRAME_4K, **_BALANCED},
    "4K: Performance": {**_TILES_4K, **_PERFORMANCE},
    "FHD: Quality": {**_FHD, **_QUALITY},
    "FHD: Balanced": {**_FULL_FRAME_FHD, **_BALANCED},
    "FHD: Performance": {**_FULL_FRAME_FHD, **_PERFORMANCE},
}
# A preset that got another name (2026-12-25; what was Performance is left out).
RENAMED = {"4K: Fastest": "4K: Performance", "FHD: Fastest": "FHD: Performance"}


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
                saved = {name: _saved_values(values, data.get("defaults"))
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
