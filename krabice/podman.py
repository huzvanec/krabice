"""Calls to the podman command, and the base image."""

import hashlib
import json
import os
import re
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
# Where Podman is started. When a krabice reaches its memory limit, Debian 13's conmon creates an empty file
# “oom” in that folder. In this one it can't, so it doesn't appear in the folder the owner is in.
START_FOLDER = "/"


def show_command(command, why: str) -> None:
    show(why, "$ " + shlex.join(str(part) for part in command))


def run(*command, why: str, stdin: str | None = None, check: str | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    """Show a command and run it. `check` is what to tell the owner when it fails.

    `why` is for the owner. Secrets go through `stdin`, never into the command, and `why` says in
    words what is sent.
    """
    show_command(command, why)
    environment = {**os.environ, "PATH": PATH}
    try:
        result = subprocess.run(
            [str(part) for part in command], input=stdin or "", capture_output=True, text=True,
            timeout=timeout, env=environment, cwd=START_FOLDER,
        )
    except FileNotFoundError:
        raise KrabiceError(f"The program “{command[0]}” is missing. Run “krabice setup” to see what to install.") from None
    except subprocess.TimeoutExpired:
        raise KrabiceError(f"{check or 'A command'} It took longer than {timeout} seconds.") from None
    if check and result.returncode:
        lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
        raise KrabiceError(f"{check}\n  {lines[-1] if lines else 'No reason was given.'}")
    return result


def watch(title: str, command: list, why: str, stdin: str = "", timeout: int = 1800) -> tuple[int, str]:
    """Show a slow command and what it prints while it runs."""
    show_command(command, why)
    return progress.follow(title, command, {**os.environ, "PATH": PATH}, timeout, stdin, START_FOLDER)


def container(name: str) -> str:
    return f"krabice-{name}"


def inspect(name: str, why: str = "") -> dict | None:
    """What Podman knows about a krabice's container. Containers that aren't from krabice are refused."""
    result = run("podman", "container", "inspect", container(name), why=why or f"Is “{name}” running?")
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
    return json.loads(run("podman", "container", "inspect", container(name), why=f"Find the network of “{name}”",
                          check="The container is gone.").stdout)[0]


def leftover(name: str, half: str, why: str) -> bool:
    """Whether an interrupted command left a second container of this krabice, called .old or .new.
    One with that name from somebody else isn't ours, so it doesn't count."""
    result = run("podman", "container", "inspect", "--format", '{{index .Config.Labels "krabice.name"}}', container(f"{name}.{half}"), why=why)
    return result.returncode == 0 and result.stdout.strip() == name


def published_ports() -> dict[int, str]:
    """The computer's ports that containers use, and which one. A stopped one still needs its port later."""
    result = run("podman", "ps", "--all", "--format", "json", why="Which ports do your containers use? krabice doesn't take those")
    return {port["host_port"] + number: container["Names"][0] for container in json.loads(result.stdout or "[]")
            for port in container.get("Ports") or [] for number in range(port.get("range") or 1)}


def execute(name: str, *command, why: str, stdin: str | None = None, root: bool = False, network: bool = False,
            check: str | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    options = ["--interactive"] if stdin is not None else []
    if root or network:
        options += ["--user", "0"]
    if network:
        options += ["--privileged"]
    return run("podman", "exec", *options, container(name), *command, why=why, stdin=stdin, check=check, timeout=timeout)


def in_podman(program: Path, request: dict, why: str):
    """Run one of krabice's helper files where Podman keeps its mounts."""
    result = run("podman", "unshare", sys.executable, "-I", program, stdin=json.dumps(request),
                 why=f"{why}. The input is the list of folders", check="The krabice's folders couldn't be changed.")
    answer = json.loads(result.stdout)
    for line in answer["done"]:
        show("", f"> {line}")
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
    with lock(".base"):  # another krabice command may be building it right now
        return _find_base() or _build_base()


def _bases(label: str) -> list[str]:
    """The bases with this label, oldest first."""
    result = run("podman", "images", "--filter", f"label={label}", "--format", "json",
                 why="Which bases for krabice are there?", check="Podman can't list its images.")
    return sorted((tag for image in json.loads(result.stdout or "[]") for tag in image.get("Names") or []
                   if tag.startswith("localhost/krabice:")), key=_age)


def has_base(tag: str) -> bool:
    return run("podman", "image", "exists", tag, why="Is the krabice's present base still there?").returncode == 0


def _find_base() -> str:
    return (_bases(f"krabice.recipe={recipe()}") or [""])[-1]


def _next_tag(today: str, present: list[str]) -> str:
    """Later builds of a day get a number above all others, also when earlier ones are deleted."""
    numbers = [(_age(tag) + [1])[1] for tag in present if tag.partition("-")[0] == today]
    return f"{today}-{max(numbers) + 1}" if numbers else today


def _age(tag: str) -> list[int]:
    return [int(part) for part in tag.partition(":")[2].split("-")]


def new_base(tell) -> str:
    """Build the base again, with Debian's newest packages and the newest T3."""
    with lock(".base"):
        return _build_base("--pull=newer", tell=tell)


def _known_t3(bases: list[str]) -> list[str]:
    """The T3 of the newest base works with krabice. The next one never gets an older T3."""
    if not bases:
        return []  # then it is the version in the Containerfile
    result = run("podman", "run", "--rm", "--network=none", bases[-1], "t3", "--version", why="Which T3 does the newest base have?")
    found = re.search(r"\d+\.\d+\.\d+", result.stdout)
    return ["--build-arg", f"KNOWN_T3={found[0]}"] if found and not result.returncode else []


def remove_old_bases() -> list[str]:
    """Delete the bases that no container uses any more, except the newest. Returns those still in use."""
    return [tag for tag in _bases("krabice.recipe")[:-1] if run(
        "podman", "rmi", tag, why="Delete an old base. Podman refuses that while a krabice still uses it").returncode]


def _build_base(*options: str, tell=None) -> str:
    if shutil.disk_usage(DATA if DATA.exists() else Path.home()).free < 4 * 10**9:
        raise KrabiceError("Building the base needs about 4 GB of free disk space. Free some space and try again.")
    bases = _bases("krabice.recipe")
    tag = _next_tag(f"localhost/krabice:{date.today():%Y%m%d}", bases)
    code, output = watch("Building the shared Debian base", [
        "podman", "build", "--layers=false", "--http-proxy=false", *options, *_known_t3(bases), "--label", f"krabice.recipe={recipe()}",
        "--tag", tag, IMAGE_FOLDER], "Build the base that all krabice share: Debian, T3 Code and small tools")
    if code:
        log = DATA / "build.log"
        write_file(log, output, "Keep what the build printed, to find the problem")
        # install-t3 says why T3 doesn't work, up to the error of Podman itself
        if told := re.search(r"^T3 Code [\d.]+ didn't start properly.*?(?=\nT3 Code |\nError: |\Z)", output, re.M | re.S):
            raise KrabiceError("The base couldn't be built:\n  " + told[0].replace("\n", "\n  ") + f"\n  Details: {short(log)}")
        last = (output.splitlines() or ["No reason was given."])[-1]
        raise KrabiceError(f"The base couldn't be built:\n  {last}\n  Often it is the internet connection. Details: {short(log)}")
    if tell and (about := [line for line in output.splitlines() if re.match(r"T3 Code [\d.]+ (is installed|doesn't work)", line)]):
        tell(about[-1])
    remove_old_bases()
    return tag


# An administrator in the krabice who can install packages, but can't mount, trace or reach the network rules.
REDUCED_RIGHTS = [
    "setpriv", "--bounding-set=-all,+chown,+dac_override,+fowner,+fsetid,+setuid,+setgid", "--inh-caps=-all",
]
