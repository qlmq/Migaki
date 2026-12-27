"""Run every check that needs no GPU, one after another, and say which failed.

    .venv\\Scripts\\python.exe tools\\check_all.py [name ...]

Names choose some of them (e.g. ``jobs avisynth``). Each check runs in its own
process with a temporary scratch folder where it takes one. Not here: the GPU
ones (tools/gpu_*.py) and studio/tasks/flashvsr/check_options.py (it runs with
FlashVSR+'s Python). A check that runs longer than TIMEOUT seconds is stopped and
fails (e.g. waiting on a dialog the check does not answer).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 300           # each check, seconds (the longest takes about 80)
# (name, arguments after the Python; "{scratch}" is a new temporary folder)
CHECKS = [
    ("translations", ["-m", "studio.translation_check"]),
    ("jobs", ["tools/check_jobs.py"]),
    ("command_tasks", ["tools/check_command_tasks.py"]),
    ("flashvsr", ["tools/check_flashvsr.py"]),
    ("engines", ["tools/check_engines.py"]),
    ("rtxvsr", ["tools/check_rtxvsr.py"]),
    ("installer", ["tools/check_installer.py"]),
    ("avisynth", ["tools/check_avisynth.py"]),
    ("job_list", ["tools/check_job_list.py"]),
    ("main_window", ["tools/check_main_window.py"]),
    ("running", ["tools/check_running.py"]),
    ("memory", ["tools/check_memory.py"]),
    ("workflows", ["tools/check_workflows.py"]),
    ("saving", ["tools/check_saving.py"]),
    ("dgindex", ["tools/check_dgindex.py"]),
    ("work_folder", ["tools/check_work_folder.py", "{scratch}"]),
    ("colors", ["tools/check_colors.py", "{scratch}"]),
    ("parameter_presets", ["tools/check_parameter_presets.py", "{scratch}"]),
    ("encode_presets", ["tools/check_encode_presets.py", "{scratch}"]),
    ("grouped_choice", ["tools/check_grouped_choice.py", "{scratch}"]),
]


def main() -> int:
    wanted = set(sys.argv[1:])
    unknown = wanted - {name for name, _ in CHECKS}
    if unknown:
        print("Unknown: " + ", ".join(sorted(unknown)) + ". Checks: "
              + ", ".join(name for name, _ in CHECKS))
        return 2
    failed = []
    for name, arguments in CHECKS:
        if wanted and name not in wanted:
            continue
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix=f"studio-{name}-") as scratch:
            command = [sys.executable, *(a.replace("{scratch}", scratch) for a in arguments)]
            try:
                result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                        encoding="utf-8", errors="replace", timeout=TIMEOUT,
                                        env={**os.environ, "PYTHONPATH": str(ROOT)})
                code, output = result.returncode, result.stdout + result.stderr
            except subprocess.TimeoutExpired as e:
                code = f"stopped after {TIMEOUT} s"
                output = "".join(part.decode("utf-8", "replace") if isinstance(part, bytes)
                                 else part or "" for part in (e.stdout, e.stderr))
        seconds = time.monotonic() - started
        if code == 0:
            print(f"OK    {name} ({seconds:.0f} s)")
        else:
            failed.append(name)
            print(f"FAIL  {name} (exit {code}, {seconds:.0f} s)")
            lines = output.strip().splitlines()
            print("\n".join("      " + line for line in lines[-25:]))
    print("all OK" if not failed else "failed: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
