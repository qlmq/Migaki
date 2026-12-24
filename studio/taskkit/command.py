"""Command task types: a task.toml that describes an external command.

    label = "Denoise (hqdn3d)"
    description = "ffmpeg's hqdn3d filter, lossless FFV1 output"
    output_extension = ".mkv"          # "" = the input's
    summary = "{strength}"             # shown after the label in the job list
    command = ["{ffmpeg}", "-hide_banner", "-y", "-i", "{input}",
               "-vf", "hqdn3d={strength}", "-c:v", "ffv1", "{output}",
               { if = { audio = true }, args = ["-c:a", "copy"] }]

    [[parameters]]
    name = "strength"
    type = "float"
    label = "Strength"
    default = 4.0
    min = 0.0
    max = 30.0

    [progress]
    format = "regex"                   # regex | json | none
    stream = "stderr"                  # stdout | stderr | both
    pattern = 'frame=\\s*(?P<frame>\\d+).*?fps=\\s*(?P<fps>[\\d.]+)'
    total = "probe"                    # the input's frame count from ffprobe
    frames = true                      # false: done / total are not frames

    [cancel]
    method = "kill"                    # kill | stdin
    text = "q"                         # written to stdin (method = stdin)
    timeout = 30                       # seconds before it is killed anyway

Placeholders in the command, cwd and env: ``{input}`` (the first input),
``{inputs}`` (every input: only as a whole argument of the command, which
becomes one argument per input), ``{output}``, ``{work}`` (the job's working folder),
``{folder}`` (this task's folder), ``{input_stem}``, ``{input_dir}``, the
parameters by name (true / false for a bool), and any other name as a tool
(``{ffmpeg}``, ``{python}``: see studio/tools.py). ``{{`` and ``}}`` are
literal braces. A table ``{ if = {name = value}, args = [...] }`` adds its
arguments only when the parameters have those values (a list of values: any
of them), as ``enabled_if`` of a parameter.

Progress, regex: named groups ``frame`` (or ``done``), ``total``,
``percent``, ``fps`` and ``stage`` in a line of the chosen stream (lines end
at '\\n' or '\\r'). JSON: lines starting with ``prefix`` followed by a JSON
object; ``done_key`` / ``total_key`` / ``fps_key`` / ``stage_key`` name its
fields (done, total, fps, stage by default). ``frames = false``: done and total
count parts of the work, not frames (a percent group never counts frames).
Lines used for progress go to the log only every ``log_every`` seconds
(default 10; 0 = all of them).

Success: the exit code is in ``[success] exit_codes`` (default [0]; the job's error has the
last line of its stderr, else of its stdout, that is not progress) and the
output file exists (unless ``writes_output = false``).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from studio import media, tools
from studio.taskkit import params
from studio.taskkit.base import Canceled, RunContext, TaskError, TaskType
from studio.taskkit.process import child_env, run_process

TOP_KEYS = {"label", "description", "command", "output_extension", "summary",
            "cwd", "env", "parameters", "progress", "cancel", "success", "writes_output"}
PROGRESS_KEYS = {"format", "stream", "pattern", "total", "prefix", "done_key", "total_key",
                 "fps_key", "stage_key", "log_every", "frames"}
CANCEL_KEYS = {"method", "text", "timeout"}
SUCCESS_KEYS = {"exit_codes"}


@dataclass
class Progress:
    format: str = "none"
    stream: str = "both"
    pattern: re.Pattern | None = None
    total: str = "none"
    prefix: str = ""
    keys: dict[str, str] = field(default_factory=lambda: {
        "done": "done", "total": "total", "fps": "fps", "stage": "stage"})
    log_every: float = 10.0
    frames: bool = True       # done / total count frames (the task's speed after it)


def _table(data, key: str, allowed: set[str]) -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ValueError(f"[{key}] must be a table")
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"[{key}]: unknown keys {sorted(unknown)}")
    return value


def _string(data, key: str, default: str = "") -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"{key!r} must be text")
    return value


def _bool(data, key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{key!r} must be true or false")
    return value


def _number(data, key: str, default: float) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError(f"{key!r} must be a number of seconds")
    return float(value)


def _text(value) -> str:
    """A value as the command and the summary show it (true / false for a bool)."""
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


def _wanted(values: dict, condition: dict) -> bool:
    """Whether the values meet an ``if`` table (a list: any of its values)."""
    return all(values.get(name) in wanted if isinstance(wanted, list) else values.get(name) == wanted
               for name, wanted in condition.items())


# The placeholders every command task has (besides its parameters).
BUILT_IN_FIELDS = {"input", "inputs", "output", "work", "folder", "input_stem", "input_dir"}
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_-]*)\}")


class _Fields(dict):
    """Placeholder values; an unknown name is looked up as a tool."""

    def __init__(self, values: dict, missing: list[str]):
        super().__init__(values)
        self.missing = missing

    def __missing__(self, name: str) -> str:
        path = tools.resolve(name)
        if path is None:
            self.missing.append(name)
            return "{" + name + "}"
        self[name] = path
        return path


class CommandTaskType(TaskType):
    def __init__(self, type_id: str, folder: Path, tr, text: str):
        super().__init__(type_id, folder, tr)
        self.text = text
        data = tomllib.loads(text)
        unknown = set(data) - TOP_KEYS
        if unknown:
            raise ValueError(f"unknown keys {sorted(unknown)}")
        self.label = _string(data, "label", type_id)
        self.description = _string(data, "description")
        self.extension = _string(data, "output_extension")
        if self.extension and not self.extension.startswith("."):
            raise ValueError("'output_extension' must start with '.' (like \".mkv\")")
        self.summary_template = _string(data, "summary")
        self.cwd = _string(data, "cwd")
        self.writes_output = _bool(data, "writes_output", True)
        env = data.get("env", {})
        if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
            raise ValueError("[env] must be a table of text values")
        self.env = dict(env)
        self.parameters = params.parse_parameters(data.get("parameters", []))
        self.command = data.get("command")
        self._check_command(self.command)
        # Every input only where the command asks for them all.
        self.multiple_inputs = any(part == "{inputs}" for part in _arguments(self.command))

        progress = _table(data, "progress", PROGRESS_KEYS)
        self.progress = Progress(format=_string(progress, "format", "none"),
                                 stream=_string(progress, "stream", "both"),
                                 total=_string(progress, "total", "none"),
                                 prefix=_string(progress, "prefix"),
                                 log_every=_number(progress, "log_every", 10),
                                 frames=_bool(progress, "frames", True))
        if self.progress.format not in ("regex", "json", "none"):
            raise ValueError("[progress] format must be regex, json or none")
        if self.progress.stream not in ("stdout", "stderr", "both"):
            raise ValueError("[progress] stream must be stdout, stderr or both")
        if self.progress.total not in ("probe", "none"):
            raise ValueError("[progress] total must be probe or none")
        if self.progress.format == "regex":
            try:
                self.progress.pattern = re.compile(_string(progress, "pattern"))
            except re.error as error:
                raise ValueError(f"[progress] pattern: {error}") from None
            if not self.progress.pattern.pattern:
                raise ValueError("[progress] format = \"regex\" needs a pattern")
        for name in ("done", "total", "fps", "stage"):
            if f"{name}_key" in progress:
                self.progress.keys[name] = _string(progress, f"{name}_key")

        cancel = _table(data, "cancel", CANCEL_KEYS)
        method = _string(cancel, "method", "kill")
        if method not in ("kill", "stdin"):
            raise ValueError("[cancel] method must be kill or stdin")
        self.cancel_text = _string(cancel, "text") if method == "stdin" else None
        self.cancel_timeout = _number(cancel, "timeout", 30)
        success = _table(data, "success", SUCCESS_KEYS)
        codes = success.get("exit_codes", [0])
        if not isinstance(codes, list) or not all(isinstance(c, int) for c in codes):
            raise ValueError("[success] exit_codes must be a list of numbers")
        self.exit_codes = codes

    def _check_command(self, command) -> None:
        if not isinstance(command, list) or not command:
            raise ValueError("'command' must be a list of arguments (the program first)")
        names = {p.name for p in self.parameters}
        for item in command:
            if isinstance(item, str):
                continue
            if not isinstance(item, dict) or set(item) - {"if", "args"} or "args" not in item:
                raise ValueError("a command entry must be text or { if = {...}, args = [...] }")
            if not isinstance(item["args"], list) or not all(isinstance(a, str) for a in item["args"]):
                raise ValueError("'args' in a command entry must be a list of text")
            condition = item.get("if", {})
            if not isinstance(condition, dict):
                raise ValueError("'if' in a command entry must be a table of parameter values")
            for name in condition:
                if name not in names:
                    raise ValueError(f"a command entry's 'if' refers to {name!r}, not a parameter")
        # {inputs} becomes one argument per input: it cannot be part of one (joined how?),
        # nor of the folder or the environment.
        for part in _arguments(command):
            if part != "{inputs}" and "inputs" in _names(part):
                raise ValueError(f"{part!r}: '{{inputs}}' can only be a whole argument "
                                 "(it becomes one argument per input); use '{input}' for the first")
        for text in (self.cwd, *self.env.values()):
            if "inputs" in _names(text):
                raise ValueError(f"{text!r}: '{{inputs}}' can only be an argument of the command")

    # -- TaskType ---------------------------------------------------------------------
    def default_values(self) -> dict:
        return params.defaults(self.parameters)

    def problems(self, values: dict) -> list[str]:
        return params.problems(self.parameters, values, self.tr)

    def saved_problems(self, values: dict) -> list[str]:
        # A queue saved before task.toml changed its parameters is set aside, not run with
        # values the command no longer takes.
        return params.saved_problems(self.parameters, values)

    def tools(self) -> list[tools.Tool]:
        """The tools the command names: placeholders that are not a parameter or one of
        the task's own ({input}, {output}, ...)."""
        own = set(self.default_values()) | BUILT_IN_FIELDS
        names = []
        for text in (*_arguments(self.command), self.cwd, *self.env.values()):
            for name in _names(text):
                if name not in own and name not in names:
                    names.append(name)
        return [tools.Tool(name) for name in names]

    def summary(self, values: dict) -> str:
        if not self.summary_template:
            return ""
        try:
            return self.summary_template.format_map(
                {name: _text(value) for name, value in {**self.default_values(), **values}.items()})
        except (KeyError, ValueError, IndexError):
            return ""

    def fingerprint(self, values: dict) -> str:
        text = json.dumps(values, sort_keys=True, default=str) + "\n" + self.text
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    def output_extension(self, values: dict, input_suffix: str) -> str:
        return self.extension or input_suffix or ".mkv"

    def create_editor(self, parent):
        if not self.parameters:
            return None
        return params.ParameterEditor(self.parameters, self.tr, parent)

    # -- running --------------------------------------------------------------------------
    def arguments(self, context: RunContext) -> tuple[list[str], dict]:
        """The command line and the placeholder values (raises TaskError for unknown names)."""
        values = {**self.default_values(), **context.values}
        first = context.input
        fields = {name: _text(value) for name, value in values.items()}
        fields.update(input=str(first), output=str(context.output), work=str(context.work_dir),
                      folder=str(self.folder), input_stem=first.stem, input_dir=str(first.parent))
        missing: list[str] = []
        mapping = _Fields(fields, missing)
        args: list[str] = []
        for item in self.command:
            if isinstance(item, str):
                parts = [item]
            elif _wanted(values, item.get("if", {})):
                parts = item["args"]
            else:
                continue
            for part in parts:
                if part == "{inputs}":
                    args.extend(str(p) for p in context.inputs)
                    continue
                try:
                    args.append(part.format_map(mapping))
                except (ValueError, IndexError, AttributeError) as error:
                    raise TaskError(self.tr("Bad placeholder in the command: {text} ({error})")
                                    .format(text=part, error=error)) from None
        if missing:
            raise TaskError(self.tr("Tool not found: {names} (set its path in Preferences > "
                                    "Tools)").format(names=", ".join(sorted(set(missing)))))
        return args, mapping

    def run(self, context: RunContext) -> None:
        args, mapping = self.arguments(context)
        env = child_env(context, {k: v.format_map(mapping) for k, v in self.env.items()})
        cwd = self.cwd.format_map(mapping) if self.cwd else str(context.work_dir)
        context.log("> " + " ".join(f'"{a}"' if " " in a else a for a in args))
        progress = self.progress
        total = None
        if progress.total == "probe":
            total = media.probe_frames(str(context.input))
            if total:
                context.progress(0, total)
        last_logged = [0.0]
        last = {"stdout": "", "stderr": ""}     # what it said last, not its progress

        def on_line(stream: str, line: str) -> None:
            used = False
            if progress.format != "none" and progress.stream in (stream, "both"):
                used = self._read_progress(line, context, total)
            if not used and line.strip():
                last[stream] = line.strip()
            if used and progress.log_every:
                now = time.monotonic()
                if now - last_logged[0] < progress.log_every:
                    return
                last_logged[0] = now
            context.log(line)

        try:
            code = run_process(args, context, on_line, cwd=cwd, env=env,
                               cancel_text=self.cancel_text, cancel_timeout=self.cancel_timeout)
        except OSError as error:
            raise TaskError(self.tr("Cannot start {program}: {error}").format(
                program=args[0], error=error)) from None
        if code is None:
            raise Canceled()
        if code not in self.exit_codes:
            problem = self.tr("{program} ended with exit code {code}").format(
                program=Path(args[0]).name, code=code)
            reason = last["stderr"] or last["stdout"]
            raise TaskError(f"{problem}: {reason}" if reason else problem)

    def _read_progress(self, line: str, context: RunContext, total: int | None) -> bool:
        progress = self.progress
        if progress.format == "regex":
            match = progress.pattern.search(line)
            if not match:
                return False
            groups = {k: v for k, v in match.groupdict().items() if v is not None}
            done = groups.get("frame", groups.get("done"))
            report = {}
            try:
                if "total" in groups:
                    report["total"] = int(float(groups["total"]))
                elif total:
                    report["total"] = total
                if done is not None:
                    report["done"] = int(float(done))
                elif "percent" in groups:
                    report["done"], report["total"] = round(float(groups["percent"]) * 10), 1000
                    report["frames"] = False
                if "fps" in groups:
                    report["fps"] = float(groups["fps"])
            except ValueError:
                return False
            if "stage" in groups:
                report["stage"] = groups["stage"]
            if not progress.frames:
                report["frames"] = False
            context.progress(**report)
            return True
        if not line.startswith(progress.prefix):
            return False
        try:
            data = json.loads(line[len(progress.prefix):])
        except ValueError:
            return False
        if not isinstance(data, dict):
            return False
        keys = progress.keys
        report = {}
        for name in ("done", "total", "fps", "stage"):
            value = data.get(keys[name])
            if value is None:
                continue
            try:
                report[name] = str(value) if name == "stage" else (
                    float(value) if name == "fps" else int(value))
            except (TypeError, ValueError):
                continue
        if "total" not in report and total:
            report["total"] = total
        if not progress.frames:
            report["frames"] = False
        if report:
            context.progress(**report)
        return True


def _arguments(command) -> list[str]:
    """Every argument the command can have (those of its ``if`` entries too)."""
    found = []
    for item in command:
        found.extend([item] if isinstance(item, str) else item["args"])
    return found


def _names(text: str) -> list[str]:
    """The placeholders in a text (not the literal braces {{ }})."""
    return _PLACEHOLDER.findall(text.replace("{{", "").replace("}}", ""))


def load(type_id: str, folder: Path, tr) -> CommandTaskType:
    text = (folder / "task.toml").read_text(encoding="utf-8-sig")   # Notepad's BOM is fine
    try:
        return CommandTaskType(type_id, folder, tr, text)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"task.toml: {error}") from None
    except ValueError as error:
        raise ValueError(f"task.toml: {error}") from None
