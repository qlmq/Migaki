"""A fake command-line tool for testing command task types.

    python fake_cli.py MODE OUTPUT [FRAMES] [DELAY]

MODE: regex (stderr "frame= N fps= F", overwritten with '\\r'), json (stdout
"@@progress {...}"), percent (stdout "progress 12.5%"), fail (exit code 3),
nooutput (exit 0, writes nothing), ignore (ignores stdin and runs long),
stdin (stops when "cancel" arrives on stdin, exit 130), text (prints UTF-8
and cp932 Japanese lines), grandchild (starts a process that keeps its stdout
and stderr open for 30 s, prints "grandchild <pid>" and ends at once).
"""

import json
import subprocess
import sys
import threading
import time

mode, output = sys.argv[1], sys.argv[2]
frames = int(sys.argv[3]) if len(sys.argv) > 3 else 20
delay = float(sys.argv[4]) if len(sys.argv) > 4 else 0.01
stop = threading.Event()

if mode == "stdin":
    def read() -> None:
        for line in sys.stdin:
            if line.strip() == "cancel":
                stop.set()
                return
    threading.Thread(target=read, daemon=True).start()

print("starting", mode, flush=True)
if mode == "grandchild":
    # Inherits this program's output (a pipe to the task) and outlives it.
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    print(f"grandchild {child.pid}", flush=True)
    frames = 1
if mode == "text":
    sys.stdout.buffer.write("日本語 UTF-8\n".encode("utf-8"))
    sys.stdout.buffer.write("日本語 cp932\n".encode("cp932"))
    sys.stdout.flush()
for frame in range(1, (100000 if mode == "ignore" else frames) + 1):
    if stop.is_set():
        print("stopped by cancel", flush=True)
        sys.exit(130)
    time.sleep(delay)
    if mode == "regex":
        sys.stderr.write(f"frame={frame:5d} fps={frame / (frame * delay):.1f} q=-1.0\r")
        sys.stderr.flush()
    elif mode == "json":
        print("@@progress " + json.dumps({"done": frame, "total": frames, "fps": 12.5}), flush=True)
    elif mode == "percent":
        print(f"progress {100 * frame / frames:.1f}%", flush=True)
if mode == "fail":
    print("something went wrong", file=sys.stderr, flush=True)
    sys.exit(3)
if mode != "nooutput":
    with open(output, "w", encoding="utf-8") as file:
        file.write(mode)
print("done", flush=True)
