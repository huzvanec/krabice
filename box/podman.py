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

from box import progress
from box.common import DATA, BoxError, lock, short, show, write_file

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
        raise BoxError(f"The program “{command[0]}” is missing. Run “box setup” to see what to install.") from None
    except subprocess.TimeoutExpired:
        raise BoxError(f"{check or 'A command'} It took longer than {timeout} seconds.") from None
    if check and result.returncode:
        lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
        raise BoxError(f"{check}\n  {lines[-1] if lines else 'No reason was given.'}")
    return result


def watch(title: str, command: list, stdin: str = "", note: str = "", timeout: int = 1800) -> tuple[int, str]:
    """Show a slow command and what it prints while it runs."""
    show_command(command, note)
    return progress.follow(title, command, {**os.environ, "PATH": PATH}, timeout, stdin)


def container(name: str) -> str:
    return f"box-{name}"


def inspect(name: str) -> dict | None:
    """What Podman knows about a box's container. Containers that aren't from box are refused."""
    result = run("podman", "container", "inspect", container(name))
    if result.returncode:
        if "no such container" in result.stderr.lower():
            return None
        raise BoxError(f"Podman doesn't answer:\n  {result.stderr.strip()}\n  Run “box setup” to check it.")
    found = json.loads(result.stdout)[0]
    if found["Config"]["Labels"].get("box.name") != name:
        raise BoxError(
            f"A container called {container(name)} exists already, but box didn't create it. "
            "Rename or remove it, or choose another name for the box."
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
    """Run one of box's helper files where Podman keeps its mounts."""
    result = run("podman", "unshare", sys.executable, "-I", program, stdin=json.dumps(request),
                 note="with the list of folders", check="The box's folders couldn't be changed.")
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
    """The base for new containers. Builds it when this version of box doesn't have one yet."""
    if tag := _find_base():
        return tag
    with lock("base"):  # another box command may be building it right now
        return _find_base() or _build_base()


def _find_base() -> str:
    result = run("podman", "images", "--filter", f"label=box.recipe={recipe()}", "--format", "json",
                 check="Podman can't list its images.")
    tags = [tag for image in json.loads(result.stdout or "[]") for tag in image.get("Names") or []
            if tag.startswith("localhost/box:")]
    return max(tags, key=_age, default="")


def _age(tag: str) -> list[int]:
    return [int(part) for part in tag.partition(":")[2].split("-")]


def new_base() -> str:
    """Build the base again, with Debian's newest packages."""
    with lock("base"):
        return _build_base("--pull=newer")


def remove_old_bases() -> list[str]:
    """Delete the bases that no container uses any more, except the newest. Returns those still in use."""
    result = run("podman", "images", "--filter", "label=box.recipe", "--format", "json", check="Podman can't list its images.")
    tags = sorted((tag for image in json.loads(result.stdout or "[]") for tag in image.get("Names") or []
                   if tag.startswith("localhost/box:")), key=_age)
    return [tag for tag in tags[:-1] if run("podman", "rmi", tag).returncode]  # refused while in use


def _build_base(*options: str) -> str:
    if shutil.disk_usage(DATA if DATA.exists() else Path.home()).free < 4 * 10**9:
        raise BoxError("Building the base needs about 4 GB of free disk space. Free some space and try again.")
    today = f"localhost/box:{date.today():%Y%m%d}"
    tag, number = today, 1
    while run("podman", "image", "exists", tag).returncode == 0:
        number += 1
        tag = f"{today}-{number}"
    code, output = watch("Building the base for all boxes", [
        "podman", "build", "--layers=false", "--http-proxy=false", *options, "--label", f"box.recipe={recipe()}",
        "--tag", tag, IMAGE_FOLDER])
    if code:
        log = DATA / "build.log"
        write_file(log, output)
        last = (output.splitlines() or ["No reason was given."])[-1]
        raise BoxError(f"The base couldn't be built:\n  {last}\n  Check your internet connection. Details: {short(log)}")
    return tag


# An administrator in the box who can install packages, but can't mount, trace or reach the network rules.
REDUCED_RIGHTS = [
    "setpriv", "--bounding-set=-all,+chown,+dac_override,+fowner,+fsetid,+setuid,+setgid", "--inh-caps=-all",
]
