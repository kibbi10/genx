"""Launch GenX with live terminal output and summarize macOS crash reports.

Run with python -m genx.diagnose, followed by any normal GenX arguments.
Use --native-stack to include the crashing thread's native stack.
"""
import json
import signal
import subprocess
import sys
import time
from pathlib import Path


def read_crash_report(path, pid):
    try:
        header, body = path.read_text(encoding="utf-8").split("\n", 1)
        json.loads(header)
        report = json.loads(body)
    except (OSError, UnicodeError, ValueError):
        return None
    if isinstance(report, dict) and report.get("pid") == pid:
        return report
    return None


def print_crash_report(path, report, *, native_stack=False):
    print(f"macOS crash report: {path}", file=sys.stderr)
    exception = report.get("exception") or {}
    termination = report.get("termination") or {}
    for message in (exception.get("type"), termination.get("indicator")):
        if message:
            print(f"  {message}", file=sys.stderr)
    if not native_stack:
        return
    threads = report.get("threads") or []
    faulting = report.get("faultingThread")
    if isinstance(faulting, int) and 0 <= faulting < len(threads):
        thread = threads[faulting]
    else:
        thread = next((entry for entry in threads if entry.get("triggered")), {})
    frames = thread.get("frames") or []
    if frames:
        print(f"Crashed thread: {thread.get('queue') or thread.get('name') or faulting}", file=sys.stderr)
    images = report.get("usedImages") or []
    for frame in frames[:50]:
        image = frame.get("imageIndex")
        library = images[image].get("name", "") if isinstance(image, int) and 0 <= image < len(images) else ""
        symbol = frame.get("symbol") or f"image offset {frame.get('imageOffset', '?')}"
        print(f"  {library} {symbol}", file=sys.stderr)


def find_crash_report(directory, pid, launched_at, timeout=6):
    deadline = time.monotonic() + timeout
    while True:
        for path in directory.glob("*.ips"):
            try:
                if path.stat().st_mtime < launched_at:
                    continue
            except OSError:
                continue
            report = read_crash_report(path, pid)
            if report is not None:
                return path, report
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.25)


def run(command, *, native_stack=False):
    launched_at = time.time()
    child = subprocess.Popen(command)
    try:
        status = child.wait()
    except KeyboardInterrupt:
        status = child.wait()
    if status >= 0:
        return status
    try:
        name = signal.Signals(-status).name
    except ValueError:
        name = str(-status)
    print(f"GenX exited on {name} (PID {child.pid}).", file=sys.stderr, flush=True)
    if sys.platform == "darwin" and -status in (signal.SIGTRAP, signal.SIGABRT, signal.SIGSEGV, signal.SIGBUS, signal.SIGILL):
        directory = Path.home() / "Library" / "Logs" / "DiagnosticReports"
        match = find_crash_report(directory, child.pid, launched_at)
        if match:
            print_crash_report(*match, native_stack=native_stack)
        else:
            print(f"No matching report appeared yet. Check {directory} for PID {child.pid}.", file=sys.stderr)
    return 128 - status


if __name__ == "__main__":
    args = [arg for arg in sys.argv[1:] if arg != "--native-stack"]
    raise SystemExit(run([sys.executable, "-u", "-X", "faulthandler", "-m", "genx", *args],
                         native_stack="--native-stack" in sys.argv[1:]))
