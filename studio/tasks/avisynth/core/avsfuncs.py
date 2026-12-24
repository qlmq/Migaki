"""The functions AviSynth scripts can call, with their parameters (for code completion).

AviSynth itself lists its own functions and the plugins' (DLLs); it does not list the
ones defined in scripts, so the .avsi files in the plugin folders are read for those.
AviSynth is loaded in a process of its own (python -m with this module), so a bad
plugin cannot take the program down.
"""

from __future__ import annotations

import ctypes
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from studio.taskkit.process import hidden_console

from .avs import read_text_file
from .errors import JobError

# This module in a process of its own: its path below the app's folder (in the app its name
# is studio_tasks.avisynth..., which only the running app knows).
APP_FOLDER = Path(__file__).resolve().parents[4]
MODULE = ".".join(Path(__file__).resolve().relative_to(APP_FOLDER).with_suffix("").parts)

TYPES = {"c": "clip", "i": "int", "f": "float", "s": "string", "b": "bool", "a": "array",
         "n": "function", ".": "any"}


@dataclass
class Param:
    name: str               # "" for a plugin's unnamed parameters
    type: str
    named: bool = False     # can be given as name=value (and left out)


@dataclass
class Function:
    name: str
    params: list[Param] = field(default_factory=list)
    source: str = ""        # "AviSynth", "plugin" or the script's file name

    def signature(self) -> str:
        return ", ".join(f"[{p.type} {p.name}]" if p.named else f"{p.type} {p.name}".strip()
                         for p in self.params)


_PLUGIN_PARAM = re.compile(r"(?:\[([^\]]*)\])?([cifsban.])([*+]?)")


def parse_plugin_params(text: str) -> list[Param]:
    """c[width]i[height]i -> clip, int width, int height."""
    return [Param(name, TYPES[kind] + ("..." if many else ""), bool(name))
            for name, kind, many in _PLUGIN_PARAM.findall(text)]


_FUNCTION = re.compile(r"^[ \t]*function[ \t]+([A-Za-z_]\w*)[ \t]*\(", re.I | re.M)
_SCRIPT_PARAM = re.compile(r'(?:([A-Za-z_][\w+*]*)\s+)?("?)([A-Za-z_]\w*)\2$')


def parse_script(text: str, source: str = "") -> list[Function]:
    """The functions a script defines."""
    found = []
    for match in _FUNCTION.finditer(text):
        # To the closing parenthesis; the list may go on over lines (\) with comments.
        depth, i = 1, match.end()
        while i < len(text) and depth:
            if text[i] == "#":
                i = text.find("\n", i)
                if i < 0:
                    break
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            i += 1
        if depth:
            continue
        inner = re.sub(r"#[^\n]*", "", text[match.end():i - 1]).replace("\\", " ")
        params = []
        for part in inner.split(","):
            m = _SCRIPT_PARAM.match(" ".join(part.split()))
            if m:
                kind = (m[1] or "any").lower()
                params.append(Param(m[3], "any" if kind == "val" else kind, bool(m[2])))
        found.append(Function(match[1], params, source))
    return found


def plugin_folders() -> list[Path]:
    """AviSynth's own plugin folders (the registry)."""
    if sys.platform != "win32":
        return []
    import winreg
    folders: list[Path] = []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\AviSynth") as key:
                for name in ("plugindir+", "plugindir2_5"):
                    try:
                        folder = Path(winreg.QueryValueEx(key, name)[0])
                    except OSError:
                        continue
                    if folder.is_dir() and folder not in folders:
                        folders.append(folder)
        except OSError:
            pass
    return folders


def script_functions(folders: list[Path]) -> list[Function]:
    """The functions of the .avsi files AviSynth loads from these folders."""
    found: dict[str, Function] = {}
    for folder in folders:
        for path in sorted(folder.glob("*.avsi")):
            try:
                functions = parse_script(read_text_file(path), path.name)
            except OSError:
                continue
            for function in functions:
                found.setdefault(function.name.lower(), function)
    return list(found.values())


def load(autoload: list[Path]) -> list[Function]:
    """Every function, with AviSynth's plugin folders and these ones. Raises JobError."""
    # pythonw.exe has no console output: use the python.exe beside it.
    python = Path(sys.executable).with_name("python.exe")
    command = [str(python if python.exists() else sys.executable), "-m", MODULE]
    try:
        result = subprocess.run(command, input=json.dumps([str(f) for f in autoload]).encode(),
                                capture_output=True, timeout=60, cwd=APP_FOLDER,
                                **hidden_console())
        data = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        raise JobError(f"Could not list AviSynth's functions: {e}") from None
    found: dict[str, Function] = {}
    for source in ("AviSynth", "plugin"):
        names = data[source]
        known = {n for n, _ in names}
        for name, params in names:
            # Plugins are also registered as <dll>_<function>: the short one is enough.
            if source == "plugin" and any(name[i + 1:] in known for i, c in enumerate(name)
                                          if c == "_" and i):
                continue
            found[name.lower()] = Function(name, parse_plugin_params(params), source)
    for function in script_functions(plugin_folders() + list(autoload)):
        found[function.name.lower()] = function     # a script's one is used before a plugin's
    return sorted(found.values(), key=lambda f: f.name.lower())


# ------------------------------------------------------ in the process of its own

class _Data(ctypes.Union):
    _fields_ = [("clip", ctypes.c_void_p), ("b", ctypes.c_char), ("i", ctypes.c_int),
                ("f", ctypes.c_float), ("s", ctypes.c_char_p), ("a", ctypes.c_void_p)]


class _Value(ctypes.Structure):     # AVS_Value
    _fields_ = [("type", ctypes.c_short), ("array_size", ctypes.c_short), ("d", _Data)]


def _query(autoload: list[str]) -> dict[str, list[tuple[str, str]]]:
    dll = ctypes.WinDLL("AviSynth.dll")
    dll.avs_create_script_environment.restype = ctypes.c_void_p
    dll.avs_get_var.restype = _Value
    dll.avs_get_var.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    dll.avs_invoke.restype = _Value
    dll.avs_invoke.argtypes = [ctypes.c_void_p, ctypes.c_char_p, _Value, ctypes.c_void_p]
    env = dll.avs_create_script_environment(6)
    if not env:
        raise OSError("AviSynth did not start")

    def invoke(name: bytes, *texts: bytes) -> None:
        items = (_Value * max(1, len(texts)))()
        for item, text in zip(items, texts):
            item.type = ord("s")
            item.d.s = text
        args = _Value(ord("a"), len(texts))
        args.d.a = ctypes.cast(items, ctypes.c_void_p).value
        dll.avs_invoke(env, name, args, None)

    def variable(name: bytes) -> str:
        value = dll.avs_get_var(env, name)
        return (value.d.s or b"").decode("mbcs") if value.type == ord("s") else ""

    for folder in autoload:
        invoke(b"AddAutoloadDir", folder.encode("mbcs", "replace"))
    invoke(b"AutoloadPlugins")
    return {source: [(n, variable(b"$Plugin!" + n.encode("mbcs") + b"!Param$"))
                     for n in dict.fromkeys(variable(key).split())]
            for source, key in (("AviSynth", b"$InternalFunctions$"),
                                ("plugin", b"$PluginFunctions$"))}


if __name__ == "__main__":
    print(json.dumps(_query(json.load(sys.stdin))), flush=True)
