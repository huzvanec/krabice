"""Show a slow command while it works: a spinner, the time, and the last lines it printed."""

import codecs
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque

from krabice import common
from krabice.common import KrabiceError

LINES = 5
cancelled = threading.Event()  # set by the screen
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
ESCAPES = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)?|.)")


def clean(line: str) -> str:
    """Output comes from inside containers, so it must not control the owner's terminal."""
    return "".join(letter for letter in ESCAPES.sub("", line).expandtabs(4) if letter.isprintable()).rstrip()


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02}"


def follow(title: str, command: list, environment: dict, timeout: int, stdin: str = "", place: str | None = None) -> tuple[int, str]:
    """Run a command and show its progress. Returns its exit code and everything it printed."""
    with tempfile.TemporaryFile() as sent:
        sent.write(stdin.encode())
        sent.seek(0)
        process = subprocess.Popen([str(part) for part in command], stdin=sent, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, env=environment, cwd=place)
    listener, live = common.listener, sys.stderr.isatty() and not common.listener
    printed: list[str] = []
    recent: deque[str] = deque(maxlen=LINES)

    def read():
        decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        rest = ""
        while chunk := os.read(process.stdout.fileno(), 65536):
            *lines, rest = re.split(r"[\r\n]", rest + decode(chunk))
            keep(lines)
        keep([rest])

    def keep(lines):
        for line in filter(None, map(clean, lines)):
            printed.append(line)
            recent.append(line)
            if listener:
                listener(f"  {line}")
            elif not live:
                print(f"  {line}", file=sys.stderr, flush=True)

    reader = threading.Thread(target=read, daemon=True)
    started, drawn, turn = time.monotonic(), 0, 0
    if listener:
        listener(f"{title}…")
    elif not live:
        print(f"{title}…", file=sys.stderr, flush=True)
    reader.start()
    try:
        while reader.is_alive():
            reader.join(0.1)
            if cancelled.is_set():
                raise KrabiceError(f"{title}: cancelled.")
            if time.monotonic() - started > timeout:
                raise KrabiceError(f"{title}: it took longer than {timeout // 60} minutes, so krabice stopped it.")
            if live:
                width = shutil.get_terminal_size().columns - 1
                head = f"{SPINNER[turn % len(SPINNER)]} {title}…  {clock(time.monotonic() - started)}"
                rows = [head[:width], *(f"\033[38;5;{common.GRAY}m{('  ' + line)[:width]}\033[0m" for line in list(recent))]
                _draw(rows, drawn)
                drawn, turn = len(rows), turn + 1
        code = process.wait()
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
        if live:
            _draw([], drawn)
    sign = "✓" if code == 0 else "✗"
    done = f"{sign} {title}  {clock(time.monotonic() - started)}"
    listener(done) if listener else print(done, file=sys.stderr, flush=True)
    return code, "\n".join(printed)


def _draw(rows: list[str], before: int) -> None:
    """Replace the rows drawn last time."""
    up = f"\033[{before}A" if before else ""
    sys.stderr.write(up + "\r\033[J" + "".join(f"{row}\n" for row in rows))
    sys.stderr.flush()
