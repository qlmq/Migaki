"""Audio presets (the encode task's; its video presets are the app's shared encoding
presets, ``taskkit.encode_presets``), built-in + user-defined, and the DGIndex task's
preprocessor (built in only: AvsBatch's user-defined preprocessors
are gone with ``# @prep``; the "prep" and "video" entries of an older presets.json are
ignored).

Built-ins cannot be edited (save under another name instead). User entries are kept
in data/tasks/avisynth/presets.json. (AvsBatch's profiles, a template with a video and
an audio preset, are not used: the template is the AviSynth task's, the presets the
encode task's.)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .storage import app_dir, load_json, save_json

NORMALIZE_NONE = "none"
NORMALIZE_PEAK = "peak"          # sample peak -> peak_db (dBFS)
NORMALIZE_LOUDNESS = "loudness"  # EBU R128 integrated loudness -> lufs, capped at true_peak
NORMALIZE_MODES = (NORMALIZE_NONE, NORMALIZE_PEAK, NORMALIZE_LOUDNESS)


@dataclass
class AudioPreset:
    name: str
    args: str = ""              # may use {expressions} of ch (channels) and sr (sample rate)
    normalize: str = NORMALIZE_NONE
    peak_db: float = -1.0
    lufs: float = -23.0
    true_peak: float = -1.0
    builtin: bool = False


@dataclass
class Preprocessor:
    """An external command run before encoding; its files become script variables.

    command: placeholders {<tool name>}, {inputs} (all inputs, quoted), {input}
             (the first, unquoted), {work} (the work folder).
    outputs: variable name -> file pattern (may use the same placeholders and
             glob wildcards; the first match, sorted, is used).
    demux_audio: after the command, convert the demuxed DGIndex audio tracks
             ("<name> T80 ... DELAY -5ms.ac3") to WAV with the delay applied,
             as wav_path_1, wav_path_2, ... (wav_path = the first, wav_count).
    """
    name: str
    command: str = ""
    outputs: dict[str, str] = field(default_factory=dict)
    demux_audio: bool = False
    builtin: bool = False


BUILTIN_AUDIO = [
    AudioPreset("Opus (loudness -23 LUFS)", "-c:a libopus -b:a {64*ch}k",
                NORMALIZE_LOUDNESS, lufs=-23.0, true_peak=-1.0, builtin=True),
    AudioPreset("Copy", "-c:a copy", NORMALIZE_NONE, builtin=True),
]

BUILTIN_PREP = [
    Preprocessor(
        "dgindex",
        '"{dgindex}" -i {inputs} -o "{work}\\prep" -ia 4 -fo 0 -yr 1 -om 2 -exit -hide',
        {"d2v_path": "{work}\\prep.d2v"},
        demux_audio=True, builtin=True),
]


def _from_dict(data: dict) -> AudioPreset:
    known = {f.name for f in fields(AudioPreset)}
    item = AudioPreset(**{k: v for k, v in data.items() if k in known})
    item.builtin = False
    return item


class PresetStore:
    _shared: tuple[float | None, PresetStore] | None = None

    @classmethod
    def current(cls) -> PresetStore:
        """A store to read, not to change: loaded again only when the file changed
        (the job list asks for every row it draws)."""
        path = app_dir() / "presets.json"
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            stamp = None
        if cls._shared is None or cls._shared[0] != stamp:
            cls._shared = (stamp, cls(path))
        return cls._shared[1]

    def __init__(self, path: Path | None = None):
        self.path = path or app_dir() / "presets.json"
        data = load_json(self.path, {})
        self.user_audio = [_from_dict(d) for d in data.get("audio", [])]

    def save(self) -> None:
        save_json(self.path, {"audio": [
            {k: v for k, v in asdict(item).items() if k != "builtin"} for item in self.user_audio]})
        PresetStore._shared = None   # current() reads it again (even within the file time's step)

    # Built-ins first; a user entry with a built-in's name is ignored.
    def audio(self) -> list[AudioPreset]:
        names = {b.name.lower() for b in BUILTIN_AUDIO}
        return BUILTIN_AUDIO + [u for u in self.user_audio if u.name.lower() not in names]

    def find_audio(self, name: str) -> AudioPreset | None:
        return next((p for p in self.audio() if p.name == name), None)
