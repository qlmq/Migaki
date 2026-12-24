"""Running external tools: line callbacks, cancellation, argument splitting (AvsBatch's).
Starting a tool without a console window and reading its lines are the app's
(studio/taskkit/process.py)."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from studio.taskkit.process import hidden_console, read_lines

from .errors import Canceled, JobError


def split_args(text: str) -> list[str]:
    """Split an argument string; quotes group, backslashes stay (Windows paths)."""
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.escape = ""
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError as e:
        raise JobError(f"Cannot split arguments ({e}): {text}") from None


def command_line(args: Sequence[str] | str) -> str:
    return args if isinstance(args, str) else subprocess.list2cmdline(list(args))


_ADDRESS = re.compile(r"\[[^\[\]]* @ [0-9a-fA-Fx]+\] ?")        # ffmpeg's "[libx264 @ 0000...] "
_LEVEL = re.compile(r"\[(panic|fatal|error|warning|info)\] ")    # with -loglevel level+...


def without_address(text: str) -> str:
    """ffmpeg's messages without the parts of it they come from."""
    return _ADDRESS.sub("", text)


class FfmpegErrors:
    """Finds the reason why ffmpeg (run with -loglevel level+info) failed among its lines:
    its first error, not one it went on after (a damaged frame of the input)."""

    def __init__(self):
        self._errors: list[str] = []
        self._last = ""

    def read(self, line: str) -> str:
        """Take a line of its stderr; the line for the log (without "[info] ")."""
        match = _LEVEL.search(line)
        if match and match.group(1) in ("panic", "fatal", "error"):
            self._errors.append(without_address(line[:match.start()] + line[match.end():]).strip())
        text = line.replace("[info] ", "", 1) if match and match.group(1) == "info" else line
        self._last = text.strip() or self._last
        return text

    def went_on(self) -> None:
        """It wrote more frames after the errors so far."""
        self._errors.clear()

    def reason(self) -> str:
        return next(filter(None, list(self._errors)), without_address(self._last))


class CancelToken:
    """Shared by a job and the UI: cancel() stops the running tool."""

    def __init__(self):
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None

    @property
    def canceled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise Canceled()

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            if self._process and self._process.poll() is None:
                self._process.kill()

    def _attach(self, process: subprocess.Popen | None) -> None:
        with self._lock:
            self._process = process
            if process and self._event.is_set():
                process.kill()


def run(args: Sequence[str] | str, cancel: CancelToken,
        on_stdout: Callable[[str], None] | None = None,
        on_stderr: Callable[[str], None] | None = None,
        cwd: str | None = None) -> int:
    """Run a tool to the end; returns its exit code. Raises Canceled."""
    cancel.check()
    try:
        process = subprocess.Popen(
            args if isinstance(args, str) else list(args),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=cwd, **hidden_console())
    except OSError as e:
        raise JobError(f"Cannot start {command_line(args)}: {e}") from None
    cancel._attach(process)
    try:
        threads = [threading.Thread(target=read_lines, args=(process.stdout, on_stdout), daemon=True),
                   threading.Thread(target=read_lines, args=(process.stderr, on_stderr), daemon=True)]
        for t in threads:
            t.start()
        code = process.wait()
        for t in threads:
            t.join()
    finally:
        cancel._attach(None)
    cancel.check()
    return code


def capture(args: Sequence[str], cancel: CancelToken | None = None) -> tuple[int, str, str]:
    """Run a short tool and return (exit code, stdout, stderr)."""
    token = cancel or CancelToken()
    out: list[str] = []
    err: list[str] = []
    code = run(args, token, out.append, err.append)
    return code, "\n".join(out), "\n".join(err)


def ffprobe_json(ffprobe: str, path: str, avisynth: bool, cancel: CancelToken | None = None) -> dict:
    """ffprobe's streams and format for a file (an .avs when avisynth is set)."""
    args = [ffprobe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format"]
    if avisynth:
        args += ["-f", "avisynth"]
    code, out, err = capture(args + [path], cancel)
    if code != 0:
        raise JobError(f"ffprobe cannot read {Path(path).name}:\n{without_address(err).strip()}")
    try:
        return json.loads(out)
    except ValueError:
        raise JobError(f"ffprobe gave no readable result for {path}:\n{err.strip()}") from None
