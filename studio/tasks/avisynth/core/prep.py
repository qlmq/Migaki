"""Preprocessing: run the template's preprocessor into the job's work folder.

The results are reused while the inputs (path, size, time) and the
preprocessor's definition stay the same; otherwise the folder is rebuilt.
"""

from __future__ import annotations

import glob
import hashlib
import json
import re
import shutil
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from .errors import JobError
from .presets import Preprocessor
from .proc import CancelToken, command_line, ffprobe_json, run
from .settings import Settings

MANIFEST = "prep.json"
AUDIO_EXTENSIONS = {".ac3", ".mpa", ".mp2", ".mp3", ".dts", ".aac", ".wav", ".pcm"}
_DELAY = re.compile(r"DELAY (-?\d+)ms", re.IGNORECASE)
_TRACK = re.compile(r" T([0-9A-Fa-f]+)\b")
_PERCENT = re.compile(r"(\d{1,3})%")
WAV_LIMIT = 4 * 1024**3 - 1024**2  # WAV sizes are 32-bit

Log = Callable[[str, str], None]           # (level, message)
Progress = Callable[[float], None]         # 0..1


class _Placeholders(dict):
    """format_map source: fixed values, then tool paths by name."""

    def __init__(self, settings: Settings, values: dict[str, str]):
        super().__init__(values)
        self.settings = settings

    def __missing__(self, key: str) -> str:
        if key in self.settings.tools:
            return self.settings.tool_path(key)
        raise JobError(f"Unknown placeholder {{{key}}} (tools: {', '.join(self.settings.tools)})")


def _fill(text: str, values: _Placeholders) -> str:
    try:
        return text.format_map(values)
    except (ValueError, IndexError) as e:
        raise JobError(f"Bad placeholder in '{text}': {e}") from None


def cache_key(prep: Preprocessor, inputs: list[str]) -> str:
    stats = []
    for name in inputs:
        st = Path(name).stat()
        stats.append([str(Path(name).resolve()), st.st_size, st.st_mtime_ns])
    definition = {k: v for k, v in asdict(prep).items() if k != "builtin"}
    blob = json.dumps({"inputs": stats, "prep": definition}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def cached_variables(prep: Preprocessor, inputs: list[str], work: Path) -> dict | None:
    """The variables of a still-valid earlier run, else None."""
    try:
        manifest = json.loads((work / MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if manifest.get("key") != cache_key(prep, inputs):
        return None
    variables = manifest.get("variables", {})
    for value in variables.values():
        if isinstance(value, str) and not Path(value).exists():
            return None
    return variables


def clear_work(work: Path) -> None:
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)


def run_prep(prep: Preprocessor, inputs: list[str], work: Path, settings: Settings,
             cancel: CancelToken, log: Log, progress: Progress) -> dict:
    """Run (or reuse) the preprocessor; returns {variable: path or number}."""
    cached = cached_variables(prep, inputs, work)
    if cached is not None:
        log("info", f"Reusing the preprocessed files in {work}")
        return cached

    clear_work(work)
    values = _Placeholders(settings, {
        "inputs": command_line(inputs),
        "input": inputs[0],
        "work": str(work),
    })
    command = _fill(prep.command, values)
    log("info", f"Preprocess ({prep.name}): {command}")

    last = [""]

    def on_output(line: str) -> None:
        match = _PERCENT.search(line)
        if match:
            progress(min(100, int(match.group(1))) / 100)
        elif line.strip():
            last[0] = line.strip()
            log("tool", line)

    code = run(command, cancel, on_output, on_output, cwd=str(work))
    if code != 0:
        raise JobError(f"Preprocess '{prep.name}' exited with code {code}"
                       + (f": {last[0]}" if last[0] else ""))

    variables: dict = {}
    for name, pattern in prep.outputs.items():
        filled = _fill(pattern, values)
        matches = sorted(glob.glob(filled)) if glob.has_magic(filled) else \
            ([filled] if Path(filled).exists() else [])
        if not matches:
            raise JobError(f"Preprocess '{prep.name}' did not produce {name} ({filled}).")
        variables[name] = matches[0]

    if prep.demux_audio:
        variables.update(_audio_to_wav(work, settings, cancel, log, progress))

    (work / MANIFEST).write_text(json.dumps(
        {"key": cache_key(prep, inputs), "variables": variables}, indent=2), "utf-8")
    return variables


def files_folder(d2v: Path) -> Path:
    """The folder of a DGIndex task's files (the WAVs, the manifest): next to its
    output project, named like it (``01-dgindex.d2v`` -> ``01-dgindex``)."""
    return d2v.with_suffix("")


def d2v_sources(d2v: Path) -> list[str] | None:
    """The source files a DGIndex project indexes (its header), or None if it cannot
    be read."""
    try:
        with open(d2v, encoding="latin-1") as file:
            if not file.readline().startswith("DGIndexProjectFile"):
                return None
            count = int(file.readline())
            # (the names are read as bytes; decoded as the system's code page)
        lines = d2v.read_bytes().splitlines()[2:2 + count]
    except (OSError, ValueError):
        return None
    names = [line.decode("mbcs", errors="replace").strip() for line in lines]
    return names if len(names) == count and all(names) else None


def source_files(inputs: list[str]) -> list[str]:
    """What a preview shows as the source: the files a DGIndex project indexes when
    that is the input (the AviSynth task after the DGIndex task), else the inputs."""
    if len(inputs) == 1 and inputs[0].lower().endswith(".d2v"):
        sources = d2v_sources(Path(inputs[0]))
        if sources and all(Path(name).is_file() for name in sources):
            return sources
    return list(inputs)


def indexed_variables(inputs: list[str]) -> dict:
    """The script variables of a DGIndex project given as the input (the DGIndex task's
    output, or a project made elsewhere): d2v_path, and the audio tracks the task
    converted (wav_path, wav_path_1..., wav_count; none for a project made elsewhere).
    {} for other inputs."""
    if len(inputs) != 1 or Path(inputs[0]).suffix.lower() != ".d2v":
        return {}
    d2v = Path(inputs[0])
    variables: dict = {"wav_count": 0, "wav_path": ""}
    try:
        saved = json.loads((files_folder(d2v) / MANIFEST).read_text("utf-8"))
        variables.update(saved.get("variables", {}))
    except (OSError, ValueError, AttributeError):
        pass   # a project without the task's files: no audio
    variables["d2v_path"] = str(d2v)
    return variables


def _audio_to_wav(work: Path, settings: Settings, cancel: CancelToken,
                  log: Log, progress: Progress) -> dict:
    """Demuxed tracks -> track_N.wav with the DELAY from their names applied."""
    tracks = [p for p in work.iterdir()
              if p.suffix.lower() in AUDIO_EXTENSIONS and _TRACK.search(p.name)
              and not p.name.startswith("track_")]
    tracks.sort(key=lambda p: int(_TRACK.search(p.name).group(1), 16))
    variables: dict = {"wav_count": len(tracks)}
    if not tracks:
        log("warn", "No audio tracks were demuxed.")
        variables["wav_path"] = ""
        return variables

    ffmpeg = settings.tool_path("ffmpeg")
    ffprobe = settings.tool_path("ffprobe")
    for number, track in enumerate(tracks, 1):
        cancel.check()
        match = _DELAY.search(track.name)
        delay_ms = int(match.group(1)) if match else 0
        info = ffprobe_json(ffprobe, str(track), avisynth=False, cancel=cancel)
        stream = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), {})
        channels = int(stream.get("channels") or 2)
        rate = int(stream.get("sample_rate") or 48000)
        duration = float(info.get("format", {}).get("duration") or 0)
        # 32-bit float unless that would pass the WAV size limit.
        codec, width = ("pcm_f32le", 4) if duration * rate * channels * 4 < WAV_LIMIT \
            else ("pcm_s16le", 2)
        if duration * rate * channels * width >= WAV_LIMIT:
            raise JobError(f"Audio track {track.name} is too long for a WAV file (4 GB).")
        if delay_ms > 0:
            filters = ["-af", f"adelay=delays={delay_ms}:all=1"]
        elif delay_ms < 0:
            filters = ["-af", f"atrim=start={-delay_ms / 1000:.3f},asetpts=PTS-STARTPTS"]
        else:
            filters = []
        target = work / f"track_{number}.wav"
        args = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "error", "-y",
                "-i", str(track), *filters, "-c:a", codec, str(target)]
        log("info", f"Audio track {number}: {track.name} -> {target.name} "
                    f"({channels} ch, delay {delay_ms:+d} ms)")
        code = run(args, cancel, None, lambda line: line.strip() and log("tool", line))
        if code != 0:
            raise JobError(f"ffmpeg could not convert {track.name} to WAV (exit {code}).")
        variables[f"wav_path_{number}"] = str(target)
        progress(number / len(tracks))
    variables["wav_path"] = variables["wav_path_1"]
    return variables
