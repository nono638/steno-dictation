"""Stand-in for steno_dictation.service.runner in tests: same protocol, no models.

python fake_runner.py MODE PIDFILE   (MODE: done | fail | hang | crash | noisy)
'hang' starts a grandchild (like a TTS engine worker) and then waits forever.
"""

import json
import subprocess
import sys
import time

mode, pidfile = sys.argv[1], sys.argv[2]
if sys.stdin.readline().strip() != "go":
    sys.exit(2)


def emit(kind, **data):
    print(json.dumps({"type": kind, **data}), flush=True)


emit("phase", name="llm", items=2)
emit("llm", provider="ollama", model="fake:1b", host="http://127.0.0.1:9", local=True)
emit("item", phase="llm", label="a", index=0, total=2)
if mode == "noisy":
    print("library chatter that is not JSON", flush=True)
    print("{not json either", flush=True)
emit("log", text="hello")
if mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    with open(pidfile, "w") as f:
        f.write(f"{child.pid}\n")
    while True:
        time.sleep(1)
if mode == "fail":
    emit("error", message="JobError: boom")
    sys.exit(1)
if mode == "crash":
    sys.exit(7)
emit("done", out_dir="x")
