"""The progress display, watched through a real terminal."""

import os
import pty
import subprocess
import sys

from krabice import common, progress

SLOW = "for i in 1 2 3 4 5 6 7 8; do echo step $i; sleep 0.15; done; printf '\\033]0;evil\\007\\033[31mred\\n'; exit {}"


def watch(code, terminal):
    program = f"import sys, os; from krabice import progress; r = progress.follow('Building', ['sh', '-c', {SLOW.format(code)!r}], dict(os.environ), 60); print(r)"
    if not terminal:
        return subprocess.run([sys.executable, "-c", program], capture_output=True, text=True)
    outer, inner = pty.openpty()
    child = subprocess.Popen([sys.executable, "-c", program], stderr=inner, stdout=subprocess.PIPE, text=True)
    os.close(inner)
    seen = b""
    try:
        while chunk := os.read(outer, 4096):
            seen += chunk
    except OSError:
        pass
    return child.communicate()[0], seen.decode()


def test_in_a_terminal():
    result, seen = watch(0, terminal=True)
    assert "(0, 'step 1" in result
    assert "⠋ Building…  0:00" in seen and "step 8" in seen
    assert seen.rstrip().endswith("✓ Building  0:01")
    assert "evil" not in seen and "\033[31m" not in seen
    frames = seen.split("\033[J")
    assert max(frame.count("\n") for frame in frames) == progress.LINES + 1
    assert frames[-1].count("\n") == 1  # the lines are gone, one line stays


def test_without_a_terminal():
    result = watch(3, terminal=False)
    assert "(3, " in result.stdout and "✗ Building" in result.stderr
    assert "  step 1\n  step 2" in result.stderr and "\033" not in result.stderr


def test_clean():
    assert progress.clean("\033[1;32mok\033[0m\tdone\x07 ") == "ok  done"


def test_colors_only_in_a_terminal(monkeypatch, capsys):
    def shown(terminal):
        monkeypatch.setattr(sys.stderr, "isatty", lambda: terminal)
        common.show("Stop it", "$ podman stop")
        common.show("", "> write a")
        common.show("", "> delete a")
        return capsys.readouterr().err

    monkeypatch.delenv("NO_COLOR", raising=False)
    assert shown(True) == ("\033[38;5;244m# Stop it\033[0m\n\033[38;5;67m$ podman stop\033[0m\n\033[38;5;65m> write a\033[0m\n"
                           "\033[38;5;131m> delete a\033[0m\n")
    plain = "# Stop it\n$ podman stop\n> write a\n> delete a\n"
    assert shown(False) == plain
    monkeypatch.setenv("NO_COLOR", "1")
    assert shown(True) == plain
