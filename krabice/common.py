"""Where things are stored, and small helpers used everywhere."""

import fcntl
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path


class KrabiceError(Exception):
    """A problem to show to the owner: plain words, and a next step."""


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


def show(line: str) -> None:
    """Tell the owner what krabice does on the computer, as a dim line."""
    if _quiet.get():
        return
    if listener:
        listener(line)
        return
    dim = sys.stderr.isatty() and "NO_COLOR" not in os.environ
    print(f"\033[2m{line}\033[0m" if dim else line, file=sys.stderr, flush=True)


HOME = Path.home().resolve()


def _xdg(variable: str, default: str) -> Path:
    value = os.environ.get(variable, "")
    base = Path(value) if value.startswith("/") else HOME / default
    return base.resolve()


CONFIG = _xdg("XDG_CONFIG_HOME", ".config") / "krabice"
DATA = _xdg("XDG_DATA_HOME", ".local/share") / "krabice"
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "krabice"

RESERVED = {"new", "list", "update", "setup", "help"}


def check_name(name: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", name) or name.endswith("-"):
        raise KrabiceError(
            f"“{name}” can't be a krabice name. Use lowercase letters, digits and hyphens, "
            "start with a letter, and keep it to 40 characters. For example: touchpad"
        )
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
    """Show a path the way people write it: ~/code/touchpad."""
    path = Path(path)
    return f"~/{path.relative_to(HOME)}" if path != HOME and path.is_relative_to(HOME) else str(path)


def write_file(path: Path, text: str, mode: int = 0o600) -> None:
    """Replace a file in one step, so a crash never leaves half of it."""
    show(f"# write {short(path)}")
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
def lock(name: str):
    """Only one krabice command at a time may change a krabice."""
    folder = DATA / "locks"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(folder / name, "w") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            show("# wait for another krabice command to finish")
            fcntl.flock(file, fcntl.LOCK_EX)
        yield
