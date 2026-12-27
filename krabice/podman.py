"""Calls to the podman command, and the base image."""

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

from krabice import progress
from krabice.common import DATA, KrabiceError, lock, short, show, write_file

IMAGE_FOLDER = Path(__file__).parent / "image"
PATH = os.environ.get("PATH", "") + ":/usr/sbin:/sbin"


def show_command(command, note: str = "") -> None:
    show("$ " + shlex.join(str(part) for part in command) + (f"  # {note}" if note else ""))


def run(*command, stdin: str | None = None, note: str = "", check: str | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    """Show a command and run it. `check` is what to tell the owner when it fails.

    Secrets go through `stdin`, never into the command, and `note` says in words what is sent.
    """
    show_command(command, note)
    environment = {**os.environ, "PATH": PATH}
    try:
        result = subprocess.run(
            [str(part) for part in command], input=stdin or "", capture_output=True, text=True,
            timeout=timeout, env=environment,
        )
    except FileNotFoundError:
        raise KrabiceError(f"The program “{command[0]}” is missing. Run “krabice setup” to see what to install.") from None
    except subprocess.TimeoutExpired:
        raise KrabiceError(f"{check or 'A command'} It took longer than {timeout} seconds.") from None
    if check and result.returncode:
        lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
        raise KrabiceError(f"{check}\n  {lines[-1] if lines else 'No reason was given.'}")
    return result


def watch(title: str, command: list, stdin: str = "", note: str = "", timeout: int = 1800) -> tuple[int, str]:
    """Show a slow command and what it prints while it runs."""
    show_command(command, note)
    return progress.follow(title, command, {**os.environ, "PATH": PATH}, timeout, stdin)


def container(name: str) -> str:
    return f"krabice-{name}"


def inspect(name: str) -> dict | None:
    """What Podman knows about a krabice's container. Containers that aren't from krabice are refused."""
    result = run("podman", "container", "inspect", container(name))
    if result.returncode:
        if "no such container" in result.stderr.lower():
            return None
        raise KrabiceError(f"Podman doesn't answer:\n  {result.stderr.strip()}\n  Run “krabice setup” to check it.")
    found = json.loads(result.stdout)[0]
    if found["Config"]["Labels"].get("krabice.name") != name:
        raise KrabiceError(
            f"A container called {container(name)} exists already, but krabice didn't create it. "
            "Rename or remove it, or choose another name for the krabice."
        )
    return found


def inspect_any(name: str) -> dict:
    return json.loads(run("podman", "container", "inspect", container(name), check="The container is gone.").stdout)[0]


def execute(name: str, *command, stdin: str | None = None, note: str = "", root: bool = False, network: bool = False,
            check: str | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    options = ["--interactive"] if stdin is not None else []
    if root or network:
        options += ["--user", "0"]
    if network:
        options += ["--privileged"]
    return run("podman", "exec", *options, container(name), *command, stdin=stdin, note=note, check=check, timeout=timeout)


def in_podman(program: Path, request: dict):
    """Run one of krabice's helper files where Podman keeps its mounts."""
    result = run("podman", "unshare", sys.executable, "-I", program, stdin=json.dumps(request),
                 note="with the list of folders", check="The krabice's folders couldn't be changed.")
    answer = json.loads(result.stdout)
    for line in answer["done"]:
        show(f"#   {line}")
    return answer["problems"]


def recipe() -> str:
    digest = hashlib.sha256()
    for path in sorted(path for path in IMAGE_FOLDER.iterdir() if path.is_file()):
        digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:16]


def base_image() -> str:
    """The base for new containers. Builds it when this version of krabice doesn't have one yet."""
    if tag := _find_base():
        return tag
    with lock("base"):  # another krabice command may be building it right now
        return _find_base() or _build_base()


def _bases(label: str) -> list[str]:
    """The bases with this label, oldest first."""
    result = run("podman", "images", "--filter", f"label={label}", "--format", "json", check="Podman can't list its images.")
    return sorted((tag for image in json.loads(result.stdout or "[]") for tag in image.get("Names") or []
                   if tag.startswith("localhost/krabice:")), key=_age)


def _find_base() -> str:
    return (_bases(f"krabice.recipe={recipe()}") or [""])[-1]


def _next_tag(today: str, present: list[str]) -> str:
    """Later builds of a day get a number above all others, also when earlier ones are deleted."""
    numbers = [(_age(tag) + [1])[1] for tag in present if tag.partition("-")[0] == today]
    return f"{today}-{max(numbers) + 1}" if numbers else today


def _age(tag: str) -> list[int]:
    return [int(part) for part in tag.partition(":")[2].split("-")]


def new_base() -> str:
    """Build the base again, with Debian's newest packages."""
    with lock("base"):
        return _build_base("--pull=newer")


def remove_old_bases() -> list[str]:
    """Delete the bases that no container uses any more, except the newest. Returns those still in use."""
    return [tag for tag in _bases("krabice.recipe")[:-1] if run("podman", "rmi", tag).returncode]  # refused while in use


def _build_base(*options: str) -> str:
    if shutil.disk_usage(DATA if DATA.exists() else Path.home()).free < 4 * 10**9:
        raise KrabiceError("Building the base needs about 4 GB of free disk space. Free some space and try again.")
    tag = _next_tag(f"localhost/krabice:{date.today():%Y%m%d}", _bases("krabice.recipe"))
    code, output = watch("Building the base for all krabice", [
        "podman", "build", "--layers=false", "--http-proxy=false", *options, "--label", f"krabice.recipe={recipe()}",
        "--tag", tag, IMAGE_FOLDER])
    if code:
        log = DATA / "build.log"
        write_file(log, output)
        last = (output.splitlines() or ["No reason was given."])[-1]
        raise KrabiceError(f"The base couldn't be built:\n  {last}\n  Check your internet connection. Details: {short(log)}")
    return tag


# An administrator in the krabice who can install packages, but can't mount, trace or reach the network rules.
REDUCED_RIGHTS = [
    "setpriv", "--bounding-set=-all,+chown,+dac_override,+fowner,+fsetid,+setuid,+setgid", "--inh-caps=-all",
]
