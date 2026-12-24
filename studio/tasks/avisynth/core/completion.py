"""What could be typed at a place in a script: functions, named arguments, variables,
directives and a few arguments' values. (No Qt: the editor shows it.)"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .avsfuncs import Function, parse_script

KEYWORDS = ("last", "true", "false", "return", "function", "global", "if", "else", "for",
            "while", "try", "catch")
# The variables the AviSynth task puts in front of a script (encoder.script_variables), and
# those it adds when it reads the DGIndex task's output (prep.indexed_variables). The
# editors' list of them (gui/variable_menu.py) and the highlighting use these names as well.
SCRIPT_VARIABLES = {
    "input_path": "the (first) input file",
    "input_path_1": "each input file: input_path_1, input_path_2, ...",
    "input_count": "number of input files",
    "work_dir": "the job's working folder, for index files (removed when the job is done)",
    "crop_left": "pixels to crop at the left", "crop_right": "pixels to crop at the right",
    "crop_top": "pixels to crop at the top", "crop_bottom": "pixels to crop at the bottom",
    "trim_start": "frames to cut at the start",
}
DGINDEX_VARIABLES = {
    "d2v_path": "the DGIndex project", "wav_path": "the first audio track (WAV)",
    "wav_path_1": "each audio track (WAV): wav_path_1, wav_path_2, ...",
    "wav_count": "number of audio tracks",
}
VARIABLES = SCRIPT_VARIABLES | DGINDEX_VARIABLES
# Lines to start from.
EXAMPLES = {
    "LWLibavVideoSource(input_path, cachedir=work_dir)":
        "the video, its index in the working folder",
    "LWLibavAudioSource(input_path, cachedir=work_dir)":
        "the audio, its index in the working folder",
    "Crop(crop_left, crop_top, -crop_right, -crop_bottom)": "the job's crop",
    "Trim(trim_start, 0)": "the job's trim",
}
DIRECTIVES = {"input": "input file extensions it reads (d2v: the DGIndex task's; none: any)",
              "crop": "default crop: left,right,top,bottom",
              "ffmpeg": "more ffmpeg output options", "ffmpeg-input": "more ffmpeg input options"}

# Offered after "# @input: ".
INPUT_EXTENSIONS = ("d2v", "mkv", "mp4", "m2ts", "ts", "mpg", "vob", "avi", "mov", "webm")

_QTGMC_PRESETS = ("Placebo", "Very Slow", "Slower", "Slow", "Medium", "Fast", "Faster",
                  "Very Fast", "Super Fast", "Ultra Fast", "Draft")
_RESIZERS = ("point", "bilinear", "bicubic", "spline16", "spline36", "spline64", "lanczos")
# (function, argument), lower case -> the strings it takes.
VALUES: dict[tuple[str, str], tuple[str, ...]] = {
    ("qtgmc", "preset"): _QTGMC_PRESETS,
    ("qtgmc", "matchpreset"): _QTGMC_PRESETS,
    ("qtgmc", "matchpreset2"): _QTGMC_PRESETS,
    ("qtgmc", "edimode"): ("NNEDI3", "NNEDI3CL", "EEDI3+NNEDI3", "EEDI3", "BWDIF+NNEDI3",
                           "TDeint", "RepYadif", "Yadif", "Bob"),
    ("qtgmc", "noisepreset"): ("Slower", "Slow", "Medium", "Fast", "Faster"),
    ("qtgmc", "denoiser"): ("fft3df", "dfttest", "KNLMeansCL"),
    ("qtgmc", "noisedeint"): ("Bob", "Generate"),
    ("qtgmc", "tuning"): ("None", "DV-SD", "DV-HD", "Animation"),
    ("smdegrain", "mode"): ("MDegrain", "MedianT", "MedianST", "MedianSTS", "TemporalSoften",
                            "TemporalSmooth", "TemporalGauss", "DFTTest", "ML3DEx", "Hybrid",
                            "TL3D", "STWM", "IQMT", "GaussST5"),
    ("z_convertformat", "resample_filter"): _RESIZERS,
    ("z_convertformat", "resample_filter_uv"): _RESIZERS,
    ("z_convertformat", "dither_type"): ("none", "ordered", "random", "error_diffusion"),
}


@dataclass
class Item:
    label: str
    kind: str                   # function, argument, variable, keyword, value, directive
    detail: str = ""
    insert: str = ""            # the text typed ("" = the label)

    @property
    def text(self) -> str:
        return self.insert or self.label


@dataclass
class Library:
    """What is known besides the script's own text."""
    functions: dict[str, Function] = field(default_factory=dict)    # lower case -> function
    variables: dict[str, str] = field(default_factory=lambda: dict(VARIABLES))


@dataclass
class Result:
    start: int                  # the typed part goes from here to the cursor
    items: list[Item]
    typed: str = ""
    prefix: bool = False        # some item starts with it


@dataclass
class _Call:
    name: str
    args: set[str]              # named arguments given before the cursor
    start: int                  # where the argument at the cursor begins


_IDENT = re.compile(r"[A-Za-z_]\w*")
_NUMBER = re.compile(r"\$[0-9A-Fa-f]+|\d+\.?\d*(?:[eE][+-]?\d+)?\w*|\.\d+")
_NAMED = re.compile(r"\s*\\?\s*([A-Za-z_]\w*)\s*=(?!=)")
_ASSIGNED = re.compile(r"^[ \t]*(?:global[ \t]+)?([A-Za-z_]\w*)[ \t]*=(?!=)", re.M)


def _continues(text: str, newline: int) -> bool:
    """Whether the statement goes on after this line end (a \\ on either side)."""
    before = text[:newline].rstrip(" \t\r")
    return before.endswith("\\") or text[newline + 1:].lstrip(" \t").startswith("\\")


def _scan(text: str, pos: int) -> tuple[str, int, list[_Call]]:
    """(what the place is in: code, string or comment; where that string or comment
    starts; the calls open around it)."""
    calls: list[_Call] = []
    i, word = 0, ""
    ends = {"/*": "*/", "[*": "*]", '"""': '"""'}
    while i < pos:
        c = text[i]
        opening = next((o for o in ends if text.startswith(o, i)), None)
        if opening:
            end = text.find(ends[opening], i + len(opening))
            if end < 0 or end + len(opening) > pos:
                return ("string" if opening == '"""' else "comment"), i, calls
            i, word = end + len(ends[opening]), ""
        elif c == "#":
            end = text.find("\n", i)
            if end < 0 or end >= pos:
                return "comment", i, calls
            i = end
        elif c == '"':
            end = text.find('"', i + 1)
            if end < 0 or end >= pos:
                return "string", i, calls
            i, word = end + 1, ""
        elif match := _IDENT.match(text, i):
            word, i = match.group(), match.end()
        elif match := _NUMBER.match(text, i):
            word, i = "", match.end()
        else:
            if c in "([{":
                calls.append(_Call(word if c == "(" else "", set(), i + 1))
            elif c in ")]}" and calls:
                calls.pop()
            elif c == "," and calls:
                named = _NAMED.match(text, calls[-1].start)
                if named:
                    calls[-1].args.add(named.group(1).lower())
                calls[-1].start = i + 1
            elif c == "\n" and not _continues(text, i):
                calls.clear()
            if not c.isspace():
                word = ""
            i += 1
    return "code", pos, calls


def _matching(items: list[Item], typed: str) -> tuple[list[Item], bool]:
    """The items with the typed text: those starting with it first (the word itself on
    top, helpers such as QTGMC_deflate below the rest), then, from two characters, those
    containing it."""
    low = typed.lower()
    first = sorted((i for i in items if i.label.lower().startswith(low)),
                   key=lambda i: (i.label.lower() != low,
                                  i.kind == "function" and "_" in i.label[len(low):]))
    rest = [i for i in items if len(low) > 1 and low in i.label.lower()[1:] and i not in first]
    return first + rest, bool(first)


def _result(start: int, items: list[Item], typed: str) -> Result:
    found, prefix = _matching(items, typed)
    return Result(start, found, typed, prefix)


def _function_item(function: Function, followed: bool) -> Item:
    detail = function.signature() or "no parameters"
    if function.source not in ("", "AviSynth"):
        detail = f"{detail}   — {function.source}"
    if followed:                        # a "(" is there already
        return Item(function.name, "function", detail)
    if not [p for p in function.params if p.type != "clip"]:
        return Item(function.name, "function", detail, function.name + "()")
    return Item(function.name, "function", detail, function.name + "(")


def complete(text: str, pos: int, library: Library,
             params: dict[str, str] | None = None) -> Result | None:
    """What fits at the cursor, or None where nothing is suggested."""
    line_start = text.rfind("\n", 0, pos) + 1
    line = text[line_start:pos]
    # Directives: "# @in|" and "# @input: d2|".
    match = re.match(r"\s*#\s*@([\w-]*)$", line)
    if match:
        items = [Item(n, "directive", d, n + ": ") for n, d in DIRECTIVES.items()]
        return _result(pos - len(match[1]), items, match[1])
    match = re.match(r"\s*#\s*@([\w-]+)\s*:(?:.*[\s,])?\s*\.?([\w-]*)$", line)
    if match:
        values = INPUT_EXTENSIONS if match[1].lower() == "input" else ()
        return _result(pos - len(match[2]), [Item(v, "value") for v in values], match[2]) \
            if values else None
    params = params or {}
    job = [Item(n, "variable", f"job parameter = {v}") for n, v in params.items()]

    place, begin, calls = _scan(text, pos)
    call = next((c for c in reversed(calls[-1:]) if c.name), None)
    if place == "comment":
        return None
    if place == "string":
        named = re.fullmatch(r"\s*\\?\s*([A-Za-z_]\w*)\s*=\s*", text[call.start:begin]) \
            if call else None
        values = VALUES.get((call.name.lower(), named[1].lower())) if named else None
        if not values or text.startswith('"""', begin):
            return None
        closed = text[pos:pos + 1] == '"'
        return _result(begin + 1, [Item(v, "value", "", v if closed else v + '"')
                                   for v in values], text[begin + 1:pos])

    match = re.search(r"(?<![\w$.])[A-Za-z_]\w*$|(?<=\.)[A-Za-z_]\w*$", line)
    typed = match.group() if match else ""
    if not typed and re.search(r"\w$|\d\.$", line):
        return None                     # in a number
    start = pos - len(typed)
    after = text[pos:]
    method = text[:start].rstrip().endswith(".")

    own = {f.name.lower(): f for f in parse_script(text, "this script")}
    functions = library.functions | own
    arguments: list[Item] = []
    if call and not method and not text[call.start:start].strip(" \t\r\n\\"):
        function = functions.get(call.name.lower())
        has_equals = re.match(r"\w*\s*=(?!=)", after) is not None
        for p in function.params if function else ():
            if not p.named or p.name.lower() in call.args:
                continue
            quoted = p.type == "string" and (call.name.lower(), p.name.lower()) in VALUES
            insert = p.name if has_equals else p.name + ('="' if quoted else "=")
            arguments.append(Item(p.name, "argument", p.type, insert))
    followed = re.match(r"\w*\s*\(", after) is not None
    calls_items = [_function_item(f, followed) for f in functions.values()]
    if method:
        return _result(start, calls_items, typed)
    known = {n.lower() for n in (*library.variables, *params)}
    assigned = dict.fromkeys(m[1] for m in _ASSIGNED.finditer(text)
                             if not (m.start(1) <= start <= m.end(1)))
    variables = [Item(n, "variable", d) for n, d in library.variables.items()] + job + \
        [Item(n, "variable", "this script") for n in assigned
         if n.lower() not in known and n.lower() not in KEYWORDS]
    others = variables + [Item(k, "keyword") for k in KEYWORDS] + calls_items
    if not typed:
        others = variables
    # A named argument comes before anything else that fits as well.
    a, b = _result(start, arguments, typed), _result(start, others, typed)
    return Result(start, a.items + b.items, typed, a.prefix or b.prefix)
