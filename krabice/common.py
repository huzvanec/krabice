"""Where things are stored, and small helpers used everywhere."""

import fcntl
import os
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path


class KrabiceError(Exception):
    """A problem to show to the owner: plain words, and a next step."""


class Declined(KrabiceError):
    """The owner said no. That isn't a problem, so it isn't shown like one."""

    def __init__(self, text: str = "Nothing was changed."):
        super().__init__(text)


listener = None  # the screen takes the lines here instead of the terminal
_quiet = ContextVar("quiet", default=False)


@contextmanager
def quiet():
    """For the screen, which looks at the krabice every few seconds. Such commands only read."""
    before = _quiet.set(True)
    try:
        yield
    finally:
        _quiet.reset(before)


@contextmanager
def collect():
    """Keep the lines instead of printing them, for what runs just before the screen opens."""
    global listener
    lines: list[str] = []
    before, listener = listener, lines.append
    try:
        yield lines
    finally:
        listener = before


# Muted, but readable on dark and light backgrounds. They are numbers of the 256 colours, because terminals show
# “dim” very differently, and most make dim blue unreadable.
GRAY, BLUE, GREEN, RED = 244, 67, 65, 131


def shade(line: str) -> int:
    """The colour for a line from `show`: commands are blue, changed files green, deleted ones red, and the rest is gray."""
    if line.startswith("> delete "):
        return RED
    return {"$ ": BLUE, "> ": GREEN}.get(line[:2], GRAY)


def show(why: str, line: str = "") -> None:
    """Tell the owner what krabice does on the computer. It reads like a commented script: a line with `#`
    says in a few words what is done, and below it is a command after `$`, or a changed file after `>`."""
    if _quiet.get():
        return
    colored = sys.stderr.isatty() and "NO_COLOR" not in os.environ
    for text in filter(None, (why and f"# {why}", line)):
        if listener:
            listener(text)
        else:
            print(f"\033[38;5;{shade(text)}m{text}\033[0m" if colored else text, file=sys.stderr, flush=True)


def ago(moment: float) -> str:
    """For example “3 days ago”."""
    seconds = max(0, time.time() - moment)
    for length, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= length:
            count = int(seconds // length)
            return f"{count} {unit}{'s' if count > 1 else ''} ago"
    return "just now"


def size(number: int | None) -> str:
    """Bytes the way people read them: 82 bytes, 340 kB, 2.1 MB, 310 MB, 1.2 GB."""
    if number is None:
        return "-"
    for unit, word in ((1e9, "GB"), (1e6, "MB"), (1e3, "kB")):
        if number >= unit:
            return f"{number / unit:.{1 if number < 10 * unit or unit == 1e9 else 0}f} {word}"
    return f"{number} bytes"


HOME = Path.home().resolve()


def listed(items: list[str]) -> str:
    """“a”, “a and b”, or “a, b and c”."""
    return " and ".join(filter(None, (", ".join(items[:-1]), items[-1])))


def _xdg(variable: str, default: str) -> Path:
    value = os.environ.get(variable, "")
    base = Path(value) if value.startswith("/") else HOME / default
    return base.resolve()


CONFIG = _xdg("XDG_CONFIG_HOME", ".config") / "krabice"
DATA = _xdg("XDG_DATA_HOME", ".local/share") / "krabice"
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "krabice"

RESERVED = {"new", "list", "update", "setup", "agents", "help"}


PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]*[a-z0-9+.]")  # for apt, a “-” at the end would mean “remove this”


def check_name(name: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", name) or name.endswith("-"):
        raise KrabiceError(
            f"“{name}” can't be a krabice name. Use lowercase letters, digits and hyphens, "
            "start with a letter, and keep it to 40 characters. For example: my-project"
        )
    return name


def check_new_name(name: str) -> str:
    """A later krabice may have more commands than today. One that exists with such a name still works: `krabice -- <name>`."""
    check_name(name)
    if name in RESERVED:
        raise KrabiceError(f"“{name}” is a command of krabice. Choose another name.")
    return name


def settings_file(name: str) -> Path:
    return CONFIG / "krabice" / f"{name}.toml"


def data_folder(name: str) -> Path:
    return DATA / "krabice" / check_name(name)


def expand(path: str) -> Path:
    if path == "~" or path.startswith("~/"):
        return HOME / path[2:]
    return Path(path)


def short(path) -> str:
    """Show a path the way people write it: ~/code/project."""
    path = Path(path)
    return f"~/{path.relative_to(HOME)}" if path != HOME and path.is_relative_to(HOME) else str(path)


def write_file(path: Path, text: str, why: str, mode: int = 0o600) -> None:
    """Replace a file in one step, so a crash never leaves half of it."""
    show(why, f"> write {short(path)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


@contextmanager
def lock(name: str, wait: bool = True):
    """Only one krabice command at a time may change a krabice. Yields whether it is locked now, which
    without `wait` can be False."""
    folder = DATA / "locks"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(folder / name, "w") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not wait:
                yield False
                return
            show("Wait for another krabice command to finish")
            fcntl.flock(file, fcntl.LOCK_EX)
        yield True
