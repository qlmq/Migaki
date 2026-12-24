"""Windows' virtual memory: what all programs together may reserve ("commit": the RAM and the
page file; memory on the GPU counts too). At the limit allocations fail although RAM is free:
the super-resolution engines, which keep a lot in RAM, stop with a MemoryError, or their
ffmpeg ends without a word. No Qt; sizes are in GB (2^30 bytes, as Windows shows them)."""

from __future__ import annotations

import ctypes
import re
import sys
import threading
from ctypes import wintypes
from pathlib import PureWindowsPath
from typing import NamedTuple

GB = 1024 ** 3
# Less than this left while a task ran: the likely reason when it failed. (FlashVSR+ itself
# leaves 3 GB when it chooses what to keep on the GPU.)
LOW = 2.0
INTERVAL = 0.2      # seconds between two looks: an engine takes 10 GB in a few seconds
# Errors that say so themselves (numpy, PyTorch's CPU allocator, Windows: the page file is too
# small). Not every MemoryError: the engines also raise it when the GPU's memory is short.
NO_MEMORY = re.compile(r"Unable to allocate .* for an array|DefaultCPUAllocator|WinError 1455")


class State(NamedTuple):
    free: float
    limit: float


class _Performance(ctypes.Structure):       # PERFORMANCE_INFORMATION
    _fields_ = [("size", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
        "commit", "commit_limit", "commit_peak", "physical", "physical_free", "cache", "kernel",
        "kernel_paged", "kernel_nonpaged", "page")] + [
        (name, wintypes.DWORD) for name in ("handles", "processes", "threads")]


class _Counters(ctypes.Structure):          # PROCESS_MEMORY_COUNTERS_EX
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in (
            "peak_working_set", "working_set", "peak_paged", "paged", "peak_nonpaged",
            "nonpaged", "pagefile", "peak_pagefile", "private")]


class _Process(ctypes.Structure):           # PROCESSENTRY32W
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("id", wintypes.DWORD),
                ("heap", ctypes.c_size_t), ("module", wintypes.DWORD),
                ("threads", wintypes.DWORD), ("parent", wintypes.DWORD),
                ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                ("name", wintypes.WCHAR * 260)]


def _kernel32():
    """Our own instance: the argument types are not set for others."""
    dll = ctypes.WinDLL("kernel32")
    dll.K32GetPerformanceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    dll.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    dll.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    dll.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    dll.Process32FirstW.argtypes = dll.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    dll.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    dll.OpenProcess.restype = wintypes.HANDLE
    dll.CloseHandle.argtypes = [wintypes.HANDLE]
    return dll


_dll = _kernel32() if sys.platform == "win32" else None


def _performance() -> _Performance | None:
    if _dll is None:
        return None
    info = _Performance()
    info.size = ctypes.sizeof(info)
    return info if _dll.K32GetPerformanceInfo(ctypes.byref(info), info.size) else None


def state() -> State | None:
    """What is free now and the limit (None: not known)."""
    info = _performance()
    if info is None:
        return None
    return State(max(0, info.commit_limit - info.commit) * info.page / GB,
                 info.commit_limit * info.page / GB)


def page_files() -> list[str]:
    """The page files as set in Windows: "D:\\pagefile.sys 8192 8192" (smallest and largest,
    MB; none or 0 0: Windows chooses)."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control"
                            r"\Session Manager\Memory Management") as key:
            return list(winreg.QueryValueEx(key, "PagingFiles")[0])
    except (OSError, TypeError):
        return []


def may_grow() -> float | None:
    """How much the limit may still rise as the page file grows (None: Windows sizes it)."""
    info = _performance()
    if info is None:
        return None
    largest = 0
    for entry in page_files():
        parts = entry.rsplit(" ", 2)
        if len(parts) < 3 or not (parts[1].isdigit() and parts[2].isdigit()) \
                or int(parts[2]) == 0:
            return None
        largest += int(parts[2]) / 1024
    return max(0.0, info.physical * info.page / GB + largest - info.commit_limit * info.page / GB)


def shortage(needed: float) -> State | None:
    """The state now if less than ``needed`` GB can be had (None: enough, or not known)."""
    now = state()
    if not needed or now is None or now.free >= needed:
        return None
    more = may_grow()
    return now if more is not None and now.free + more < needed else None


def programs(count: int = 3) -> list[tuple[str, int, float]]:
    """The programs that reserve the most now: (name, processes, GB), the most first. Those of
    Windows and of other users are not readable and left out."""
    if _dll is None:
        return []
    snapshot = _dll.CreateToolhelp32Snapshot(2, 0)      # TH32CS_SNAPPROCESS
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return []
    found: dict[str, list] = {}
    entry = _Process()
    entry.size = ctypes.sizeof(entry)
    more = _dll.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        handle = _dll.OpenProcess(0x1000, False, entry.id)  # QUERY_LIMITED_INFORMATION
        if handle:
            counters = _Counters()
            counters.size = ctypes.sizeof(counters)
            if _dll.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.size):
                item = found.setdefault(PureWindowsPath(entry.name).stem, [0, 0])
                item[0] += 1
                item[1] += counters.private
            _dll.CloseHandle(handle)
        more = _dll.Process32NextW(snapshot, ctypes.byref(entry))
    _dll.CloseHandle(snapshot)
    ranked = sorted(found.items(), key=lambda item: -item[1][1])
    return [(name, processes, size / GB) for name, (processes, size) in ranked[:count]]


def programs_text(count: int = 3) -> str:
    """"firefox 19.8 GB, python 2.1 GB, ..."."""
    return ", ".join(f"{name} {size:.1f} GB" for name, _, size in programs(count))


class Watch:
    """Keeps the least that was free while a task runs (``with Watch() as watch``)."""

    def __init__(self):
        self.lowest: State | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._look, name="memory", daemon=True)

    def _look(self) -> None:
        while True:
            now = state()
            if now is None:
                return
            if self.lowest is None or now.free < self.lowest.free:
                self.lowest = now
            if self._stop.wait(INTERVAL):
                return

    def __enter__(self) -> Watch:
        self._thread.start()
        return self

    def __exit__(self, *_error) -> None:
        self._stop.set()
        self._thread.join()

    def ran_out(self, error: str) -> bool:
        """Whether that may be why the task failed with ``error``."""
        return self.lowest is not None and (
            self.lowest.free < LOW or NO_MEMORY.search(error) is not None)
