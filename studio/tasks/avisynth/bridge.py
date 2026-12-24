"""Between the app's task context and AvsBatch's core: the cancel, the log and
the progress, and the tools (shared by the AviSynth, the DGIndex and the encode task)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from studio.taskkit.base import RunContext
from studio.tools import Tool

from .core.encoder import Callbacks
from .core.proc import CancelToken

PREFIXES = {"warn": "Warning: ", "error": "Error: "}

# One description for the three tasks (Preferences > Tools shows the first one given).
# ffprobe is the app's own (studio.tools.APP_TOOLS), with its description.
FFMPEG = Tool("ffmpeg", "Opens the scripts, encodes, converts the DVD's audio to WAV and "
                        "makes the previews")


@contextmanager
def cancel_bridge(context: RunContext) -> Iterator[CancelToken]:
    """A token that the app's cancel sets (it stops the running tool)."""
    token = CancelToken()
    finished = threading.Event()

    def watch() -> None:
        while not finished.is_set():
            if context.canceled.wait(0.2):
                token.cancel()
                return

    threading.Thread(target=watch, daemon=True).start()
    try:
        yield token
    finally:
        finished.set()


def task_callbacks(context: RunContext, tr) -> Callbacks:
    def log(level: str, message: str) -> None:
        for line in str(message).splitlines() or [""]:
            context.log(PREFIXES.get(level, "") + line)

    return Callbacks(
        log=log,
        stage=lambda text: context.progress(stage=tr(text)),
        # The counts replace the stage name once frames are made.
        progress=lambda done, total, fps: context.progress(
            done=done, total=total or None, fps=fps or None, stage=""),
        part=lambda done: context.progress(done=int(done * 1000), total=1000, stage="",
                                           frames=False))
