"""AviSynth helpers: literals, user parameters, templates and script output.

A template is a named script (templates.py). The generated script is the template with
variable assignments inserted at the top, e.g.

    crop_left = 8
    d2v_path = "C:\\Temp\\studio\\<job id>\\01-dgindex.d2v"
    <template text>

Directives in comments configure the job:

    # @input: d2v                    the input file extensions it reads (none: any)
    # @crop: 8,8,0,0                 default crop (left, right, top, bottom)
    # @ffmpeg-input: -avisynth_flags +sar   ffmpeg options before -i
    # @ffmpeg: -aspect 16:9          ffmpeg output options
"""

from __future__ import annotations

import ctypes
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from studio.branding import APP_NAME

from .errors import JobError

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_INT = re.compile(r"[+-]?\d+\Z")
_HEX = re.compile(r"\$[0-9A-Fa-f]+\Z")
_FLOAT = re.compile(r"[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?\Z")
_DIRECTIVE = re.compile(r"^\s*#\s*@([A-Za-z][\w-]*)\s*:\s*(.*?)\s*$")

# AviSynth+ reads scripts in the ANSI code page (UTF-8 paths come out garbled,
# a UTF-8 BOM is an error), so generated scripts are written in it.
SCRIPT_ENCODING = "mbcs" if sys.platform == "win32" else "utf-8"


# ---------------------------------------------------------------- literals

def quote(text: str) -> str:
    """An AviSynth string literal (no escapes exist; triple quotes allow ")."""
    if '"' not in text:
        return f'"{text}"'
    if '"""' not in text and not text.endswith('"'):
        return f'"""{text}"""'
    raise JobError(f"Cannot write this text as an AviSynth string: {text}")


def literal(value: object) -> str:
    """A Python value as an AviSynth literal."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = repr(value)
        return text if any(c in text for c in ".en") else text + ".0"
    if isinstance(value, Path):
        return quote(ansi_path(value))
    return quote(str(value))


def auto_literal(text: str) -> str:
    """A user-typed parameter value as an AviSynth literal, guessing its type.

    integers, $hex, floats -> numbers; true/false -> bool; "..." -> as typed;
    anything else -> a string.
    """
    value = text.strip()
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        return value
    if value.lower() in ("true", "false"):
        return value.lower()
    if _INT.match(value):
        return str(int(value))
    if _HEX.match(value):
        return value
    if _FLOAT.match(value):
        return literal(float(value))
    return quote(value)


def raw_value(text: str) -> str:
    """A parameter value as typed (for ffmpeg templates); surrounding quotes removed."""
    value = text.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value


def parse_params(text: str, convert=None) -> dict[str, str]:
    """`name=value` lines -> {name: AviSynth literal} (or convert(value)).
    Blank and # lines are skipped."""
    convert = convert or auto_literal
    params: dict[str, str] = {}
    problems: list[str] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep:
            problems.append(f"line {number}: expected name=value")
        elif not IDENTIFIER.match(name):
            problems.append(f"line {number}: '{name}' is not a valid variable name")
        elif name.lower() in (p.lower() for p in params):
            problems.append(f"line {number}: '{name}' is set twice")
        else:
            try:
                params[name] = convert(value)
            except JobError as e:
                problems.append(f"line {number}: {e}")
    if problems:
        raise JobError("Parameters: " + "; ".join(problems))
    return params


# ------------------------------------------------------------- ANSI paths

def _encodable(text: str) -> bool:
    try:
        text.encode(SCRIPT_ENCODING, "strict")
        return True
    except UnicodeEncodeError:
        return False


def ansi_path(path: Path | str) -> str:
    """A path AviSynth can open: itself, or its 8.3 short name if it has
    characters the ANSI code page cannot hold."""
    text = str(path)
    if _encodable(text):
        return text
    if sys.platform == "win32":
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(text, buffer, len(buffer))
        if 0 < length < len(buffer) and _encodable(buffer.value):
            return buffer.value
    raise JobError(
        f"AviSynth cannot open this path (characters outside the ANSI code page, "
        f"and no short name is available): {text}")


def write_script(path: Path, text: str) -> None:
    try:
        data = text.encode(SCRIPT_ENCODING, "strict")
    except UnicodeEncodeError as e:
        bad = text[e.start:e.end]
        line = text.count("\n", 0, e.start) + 1
        raise JobError(
            f"The script has a character AviSynth cannot read ({bad!r}, line {line} of "
            f"{path.name}). Remove it from the template or parameters.") from None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))


# --------------------------------------------------------------- templates

def read_text_file(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp932", errors="replace")


@dataclass
class Template:
    name: str
    text: str
    directives: dict[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, name: str, text: str) -> Template:
        directives: dict[str, str] = {}
        for line in text.splitlines():
            match = _DIRECTIVE.match(line)
            if match:
                key = match.group(1).lower()
                value = match.group(2)
                directives[key] = f"{directives[key]} {value}" if key in directives else value
        return cls(name, text, directives)

    @property
    def inputs(self) -> tuple[str, ...]:
        """The input extensions it reads ('.d2v', lower case; () = any): ``# @input: d2v,
        mkv`` (commas or spaces, the dot optional)."""
        words = re.split(r"[\s,;]+", self.directives.get("input", "").lower())
        return tuple(dict.fromkeys("." + w.lstrip(".") for w in words if w.lstrip(".")))

    @property
    def ffmpeg_input(self) -> str:
        return self.directives.get("ffmpeg-input", "")

    @property
    def ffmpeg_output(self) -> str:
        return self.directives.get("ffmpeg", "")

    @property
    def crop(self) -> tuple[int, int, int, int]:
        """Default crop as (left, right, top, bottom)."""
        value = self.directives.get("crop", "").strip()
        if not value:
            return (0, 0, 0, 0)
        parts = [p.strip() for p in value.split(",")]
        try:
            numbers = tuple(int(p) for p in parts)
        except ValueError:
            numbers = ()
        if len(numbers) != 4:
            raise JobError(f"Template {self.name}: '# @crop:' needs 4 integers "
                           f"(left, right, top, bottom), got '{value}'")
        if min(numbers) < 0:
            raise JobError(f"Template {self.name}: '# @crop:' cannot be negative, got '{value}'")
        return numbers  # type: ignore[return-value]


_STRING_OR_COMMENT = re.compile(r'("""[\s\S]*?"""|"[^"\n]*")|#[^\n]*')


def uses_variable(script: str, name: str) -> bool:
    """Whether the script has the variable ``name`` (not only in a comment)."""
    code = _STRING_OR_COMMENT.sub(lambda m: m[1] or "", script)
    return re.search(rf"\b{name}\b", code, re.I) is not None


def render(template_text: str, variables: dict[str, str], autoload: list[Path] = ()) -> str:
    """The script: assignments of {name: AviSynth literal}, AddAutoloadDir() for the
    plugin folders, then the template."""
    lines = [f"# Generated by {APP_NAME} from a template. Changes here are lost."]
    lines += [f"{name} = {value}" for name, value in variables.items()]
    if autoload:
        lines += ["", "# Plugin folders (Preferences > AviSynth > Plugin folders)"]
        lines += [f"AddAutoloadDir({literal(Path(folder))})" for folder in autoload]
    return "\n".join(lines) + "\n\n" + template_text.rstrip() + "\n"


def script_error_line(message: str, script: str) -> int | None:
    """The line of the script file (its name) an AviSynth error names, if any."""
    found = re.findall(re.escape(script) + r", line (\d+)", message)
    return int(found[-1]) if found else None


def template_line(generated: str, template_text: str, line: int) -> int | None:
    """Which line of the template is this line of the script render() made from it (None:
    above the template, in the variables and plugin folders)."""
    lines = template_text.rstrip().count("\n") + 1
    number = line - (generated.rstrip("\n").count("\n") + 1 - lines)
    return number if 1 <= number <= lines else None

