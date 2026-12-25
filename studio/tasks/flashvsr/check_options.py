"""Check that options.py, encode.py and presets.py match FlashVSR+'s run_stream parser.

Run with FlashVSR+'s Python (it imports run_stream, so torch is loaded; no GPU
is used):

    <FlashVSR+ folder>\\.venv\\Scripts\\python.exe studio\\tasks\\flashvsr\\check_options.py [FLASHVSR_FOLDER]

The folder defaults to the tool "flashvsr" (Preferences > Tools). The translations are
checked by the app's ``python -m studio.translation_check``.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parents[2]
# Parser options the task handles itself or on purpose does not offer.
_SPECIAL = {"input", "tile", "full_frame", "progress_json", "help",
            "output", "output_dir", "output_name", "benchmark",
            "audio", "audio_fallback",   # --no-audio always: the app adds the audio
            "serial_tiny_decoder"}       # a shorthand for --tiny-decoder-mode serial


_ENCODING = {"video_codec", "video_preset", "video_quality", "video_tune", "video_pix_fmt",
             "video_threads", "nvenc_options", "x265_params", "x264_params", "svtav1_params"}
# (encode.py passes them)


def _task_modules():
    """options.py, presets.py and encode.py as a package (they use relative imports)."""
    sys.path.insert(0, str(APP))  # presets.py reads the app's data folder
    spec = importlib.util.spec_from_file_location(
        "_flashvsr_task", HERE / "text.py", submodule_search_locations=[str(HERE)])
    package = importlib.util.module_from_spec(spec)
    sys.modules["_flashvsr_task"] = package
    import importlib as il

    return tuple(il.import_module(f"_flashvsr_task.{name}")
                 for name in ("options", "presets", "encode"))


def _engine_folder() -> Path:
    if len(sys.argv) > 1:
        return Path(sys.argv[1])
    from studio import tools

    folder = tools.resolve("flashvsr", tools.Tool("flashvsr", folder=True))
    if not folder:
        raise SystemExit("Give the FlashVSR+ folder or set the tool \"flashvsr\" in Preferences > Tools")
    return Path(folder)


def _encoding_problems(encode, parser, table, from_args) -> list[str]:
    """encode.py: its codecs are what the engine's encoders accept, every setting arrives as
    meant, and values saved in the earlier form (None = the codec's default) keep theirs."""
    problems = []

    def encoder(values: dict):
        return from_args(parser.parse_args(["--input", "i", *encode.to_args(values)]),
                         preflight=False)
    if set(encode.CODECS) != set(table):
        problems.append(f"codecs {tuple(encode.CODECS)} != CLI {tuple(table)}")
    for codec, mine in encode.CODECS.items():
        spec = table[codec]
        tunes = {*mine.tunes, *encode.encoding.NOT_OFFERED_TUNES.get(codec, ())}
        for what, have, want in (
                ("presets", mine.presets, spec.presets), ("tunes", tunes, spec.tunes),
                ("formats", {*mine.formats, *encode.NOT_OFFERED_FORMATS.get(codec, ())},
                 set(spec.pixel_formats) - set(encode.SAME_FORMAT))):
            if set(have) != set(want):
                problems.append(f"{codec} {what}: task {have} != CLI {want}")
        if mine.presets and mine.max_quality != spec.max_quality:
            problems.append(f"{codec} quality: up to {mine.max_quality} != {spec.max_quality}")
        values = {**encode.DEFAULTS, "codec": codec}
        for end, choices, key in (("preset", mine.presets, "resolved_preset"),
                                  ("tune", mine.tunes, "resolved_tune"),
                                  ("format", mine.formats, "pixel_format")):
            problems += [f"{codec} {end} {choice}: {got}" for choice in choices
                         if (got := getattr(encoder({**values, f"{codec}_{end}": choice}),
                                            key)) != choice]
        if mine.min_threads is not None:
            for threads in (mine.min_threads, 7):
                got = encoder({**values, f"{codec}_threads": threads}).resolved_threads
                if got != threads:
                    problems.append(f"{codec} threads {threads}: {got}")
        if f"{codec}_params" in values:
            field = encode.encoding.PARAMETERS[codec][0][2:].replace("-", "_")
            text = "-bf 3 -x 1" if codec.endswith("_nvenc") else "a=1:b=2"
            for text in (values[f"{codec}_params"], text):
                got = getattr(encoder({**values, f"{codec}_params": text}), field)
                if got != text:
                    problems.append(f"{codec}: its parameters arrive as {got!r}")
        old = {"video_codec": codec, "video_preset": None, "video_quality": None,
               "video_tune": None, "video_pix_fmt": None, "video_threads": None,
               "x265_params": "a=1", "container": "auto", "audio_fallback": "flac"}
        new = encode.upgraded(old)
        wanted = {**values, "audio_fallback": "flac",
                  "libx265_params": values["libx265_params"] + ":a=1", "encode_preset": ""}
        if new != wanted:
            problems.append(f"{codec}: earlier values became {new}")
    return problems


def _ignored_problems(options, presets, encode, parser) -> list[str]:
    """What FlashVSR+ would warn it ignores: none, for each built-in processing preset with each
    built-in encoding preset, as the task passes them (with --no-audio)."""
    from inference.run_stream import _ignored_options

    from studio.taskkit import encode_presets

    # The built-in presets only (no file of the user's).
    view = encode.encoding.EncodePresetView(encode_presets.EncodePresets(HERE / "(none).json"))
    problems = []
    for name, preset in presets.BUILTIN_PRESETS.items():
        for encoding_name in encode_presets.BUILT_IN:
            values = {**options.default_values(), **encode.DEFAULTS, **preset,
                      **view.values(encoding_name)}
            args = options.to_args(values, "in.mp4", "o.mp4", encode.to_args(values))
            ignored = _ignored_options(parser.parse_args([*args, "--no-audio"]))
            problems += [f"{name} with {encoding_name}: {line}" for line in ignored]
    return problems


def main() -> int:
    options, presets, encode = _task_modules()
    folder = _engine_folder()
    sys.path.insert(0, str(folder))
    from inference.run_stream import build_parser
    from inference.output import CODECS, video_encoder_from_args

    parser = build_parser()
    problems = []
    actions = {a.dest: a for a in parser._actions if a.dest not in _SPECIAL}
    for dest, action in actions.items():
        option = options.OPTION_BY_KEY.get(dest)
        if dest in _ENCODING:
            continue
        if option is None:
            problems.append(f"missing in the task: {action.option_strings[0]}")
            continue
        if option.flag not in action.option_strings:
            problems.append(f"{dest}: flag {option.flag} not in {action.option_strings}")
        if option.default != action.default:
            problems.append(f"{dest}: default {option.default!r} != CLI {action.default!r}")
        negatable = isinstance(action, argparse.BooleanOptionalAction)
        if option.negatable != negatable:
            problems.append(f"{dest}: negatable {option.negatable} != CLI {negatable}")
        kinds = (("choice",) if action.choices and action.nargs != "?" else
                 ("bool",) if action.nargs == 0 else
                 {int: ("int",), float: ("float",)}.get(action.type, ("str", "dir", "file", "choice")))
        if option.kind not in kinds:
            problems.append(f"{dest}: kind {option.kind} != CLI {' / '.join(kinds)}")
        if action.choices and not callable(option.choices):
            if set(map(str, option.choices)) != set(map(str, action.choices)):
                problems.append(f"{dest}: choices {option.choices} != CLI {tuple(action.choices)}")
    for option in options.OPTIONS:
        if option.flag and option.key not in actions:
            problems.append(f"task option {option.flag} is not in the CLI parser")
    # Every non-default value must round-trip through the real parser.
    values = options.default_values()
    values.update(height=2160, split="tile", color_correction=True, dit_dtype="fp16",
                  decoder_tile_height=0, decoder_tile_width=0,
                  codec="libx265", libx265_quality=14.0, libx265_params="aq-mode=3", seed=7,
                  preset="4K: Balanced", encode_preset="AV1 NVENC",
                  extra_args="--video-threads 8")
    values = {**encode.DEFAULTS, **values}
    parsed = parser.parse_args(options.to_args(values, "in.mp4", "C:/out dir/x.mp4",
                                               encode.to_args(values)))
    expected = {"height": 2160, "tile": True, "color_correction": True, "dit_dtype": "fp16",
                "decoder_tile_height": 0, "decoder_tile_width": 0,
                "video_codec": "libx265", "video_preset": "slow", "video_quality": 14.0,
                "x265_params": "aq-mode=3", "output": "C:/out dir/x.mp4", "seed": 7,
                "input": "in.mp4", "video_threads": 8}
    for key, value in expected.items():
        if getattr(parsed, key) != value:
            problems.append(f"round trip {key}: {getattr(parsed, key)!r} != {value!r}")
    # Built-in presets set only their own kind's options and must parse.
    for name, preset in presets.BUILTIN_PRESETS.items():
        problems += [f"process preset {name!r} sets other options: {key}" for key in preset
                     if key not in options.OPTION_BY_KEY]
        parser.parse_args(options.to_args({**options.default_values(), **preset}, "in.mp4", "o.mp4"))
    problems += _encoding_problems(encode, parser, CODECS, video_encoder_from_args)
    problems += _ignored_problems(options, presets, encode, parser)
    for line in problems:
        print("NG", line)
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
