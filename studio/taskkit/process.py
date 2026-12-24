"""Running a child process for a task: output lines, cancel, no console window.

``run_process`` starts the program, reads stdout and stderr on threads (lines
end at '\\n' or '\\r', so progress that overwrites one line arrives as lines
too), calls ``on_line(stream, line)`` for each, and waits with a poll loop
(on Windows ``Popen.wait()`` cannot be interrupted). When the context's
cancel is set it writes the cancel text to stdin, or kills the process tree,
and kills the tree anyway after ``cancel_timeout`` seconds (the exit code after a
cancel text goes to the log). The child gets no stdin unless the cancel is sent
through it. ``remove_files`` deletes what a killed child left behind.

When the program has ended, its output is read to the end, but only while it
keeps coming: a process it started that still holds the output open (and
outlives it) is not waited for (``OUTPUT_GRACE``); what it writes later is not
passed on, and the log says so.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from studio.taskkit.base import RunContext

POLL_SECONDS = 0.1
KILL_AGAIN_SECONDS = 5.0     # a kill after the cancel timeout that did not work is repeated
OUTPUT_GRACE = 2.0           # after the program ended: wait this long for more of its output
OUTPUT_LIMIT = 30.0          # ... and no longer than this in all, even while lines keep coming


def hidden_console() -> dict:
    """Popen arguments that start a console tool without showing a window.

    A new console, hidden, rather than CREATE_NO_WINDOW: without a console of its
    own ffprobe 9.1 takes ~2.5 s just to start (0.2 s with one; ffmpeg is not
    affected). Measured from python.exe and pythonw.exe on Windows 11 (AvsBatch)."""
    if sys.platform != "win32":
        return {}
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0                                  # SW_HIDE
    return {"creationflags": subprocess.CREATE_NEW_CONSOLE, "startupinfo": info}


def decode(data: bytes) -> str:
    """A tool's output: UTF-8, else the system's code page."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("mbcs" if sys.platform == "win32" else "latin-1", errors="replace")


def read_lines(stream, on_line: Callable[[str], None] | None) -> None:
    """Read a stream to the end, calling ``on_line`` per line that is not empty ('\\n' or
    '\\r' ends one, so progress that overwrites a line arrives too). None: only drain it.
    Also the AviSynth task's tools (tasks/avisynth/core/proc.py)."""
    buffer = b""
    while True:
        chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
        if not chunk:
            break
        buffer += chunk
        while True:
            cut = min((i for i in (buffer.find(b"\n"), buffer.find(b"\r")) if i >= 0), default=-1)
            if cut < 0:
                break
            line, buffer = buffer[:cut], buffer[cut + 1:]
            if line and on_line is not None:
                on_line(decode(line).rstrip())
    if buffer.strip() and on_line is not None:
        on_line(decode(buffer).rstrip())


def kill_tree(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        process.kill()


def run_process(args: list[str], context: RunContext, on_line: Callable[[str, str], None],
                cwd: str | None = None, env: dict[str, str] | None = None,
                cancel_text: str | None = None, cancel_timeout: float = 30.0) -> int | None:
    """Run to the end; the exit code, or None if it was canceled (and killed or ended).
    ``on_line`` is called on the reader threads, one call at a time, and not after this
    returns."""
    process = subprocess.Popen(
        args, cwd=cwd, env=env or context.env or None,
        stdin=subprocess.PIPE if cancel_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, **hidden_console())
    output = _Output(on_line)
    threads = [threading.Thread(target=read_lines, args=(stream, lambda line, n=name: output.line(n, line)),
                                daemon=True)
               for stream, name in ((process.stdout, "stdout"), (process.stderr, "stderr"))]
    for thread in threads:
        thread.start()
    canceled_at: float | None = None
    killed_at: float | None = None
    try:
        while process.poll() is None:
            if canceled_at is None and context.canceled.is_set():
                canceled_at = time.monotonic()
                if cancel_text is not None:
                    try:
                        process.stdin.write((cancel_text + "\n").encode("utf-8"))
                        process.stdin.flush()
                    except OSError:
                        kill_tree(process)
                else:
                    kill_tree(process)
            elif canceled_at is not None and time.monotonic() - canceled_at > cancel_timeout:
                # Once in the log; again only if the kill has not ended it after a while.
                if killed_at is None:
                    context.log(f"Still running {cancel_timeout:g} s after the cancel: killed")
                if killed_at is None or time.monotonic() - killed_at > KILL_AGAIN_SECONDS:
                    killed_at = time.monotonic()
                    kill_tree(process)
            time.sleep(POLL_SECONDS)
    except BaseException:
        kill_tree(process)
        raise
    finally:
        if not output.wait(threads):
            context.log("The program ended, but a process it started still holds its output "
                        "open: not waiting for it (what it writes later is not read)")
        for stream, thread in ((process.stdin, None), (process.stdout, threads[0]),
                               (process.stderr, threads[1])):
            # A stream still being read is left to its thread (closing it would wait for
            # the read): the thread ends when the process holding it does.
            if stream is not None and (thread is None or not thread.is_alive()):
                try:
                    stream.close()
                except OSError:
                    pass
    if canceled_at is None:
        return process.returncode
    if cancel_text is not None:
        context.log(f"Ended with exit code {process.returncode} "
                    f"{time.monotonic() - canceled_at:.1f} s after the cancel")
    return None


class _Output:
    """Passes the reader threads' lines on, one at a time, until ``wait`` gives up."""

    def __init__(self, on_line: Callable[[str, str], None]):
        self.on_line = on_line
        self.lock = threading.Lock()
        self.count = 0
        self.open = True

    def line(self, stream: str, line: str) -> None:
        with self.lock:
            if self.open:
                self.count += 1
                self.on_line(stream, line)

    def wait(self, threads: list[threading.Thread]) -> bool:
        """Wait for the readers to reach the end (while lines keep coming, up to
        ``OUTPUT_LIMIT``); False if one is still reading (later lines are dropped)."""
        start = time.monotonic()
        deadline, seen = start + OUTPUT_GRACE, self.count
        while any(thread.is_alive() for thread in threads):
            now = time.monotonic()
            if self.count != seen:
                deadline, seen = now + OUTPUT_GRACE, self.count
            if now > min(deadline, start + OUTPUT_LIMIT):
                with self.lock:
                    self.open = False
                return False
            for thread in threads:
                thread.join(0.05)
        return True


def remove_files(paths: list[str]) -> list[str]:
    """Delete the temporary files a stopped child announced; the ones that are still there."""
    left = []
    for name in filter(None, paths):
        path = Path(name)
        for _ in range(30):  # a program that was just killed may still hold it
            try:
                path.unlink(missing_ok=True)
                break
            except PermissionError:
                time.sleep(0.1)
            except OSError:
                break
        if path.exists():
            left.append(str(path))
    return left


def child_env(context: RunContext, extra: dict[str, str]) -> dict[str, str]:
    env = dict(context.env or os.environ)
    env.update(extra)
    return env
