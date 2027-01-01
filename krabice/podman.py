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

    `why` tells the owner in a few words what the command does. Secrets go through `stdin`, never into the
    command, and `why` ends with what is sent: “(input: …)”.
    """
    show_command(command, why)
    environment = {**os.environ, "PATH": PATH}
    try:
        result = subprocess.run(
            [str(part) for part in command], input=stdin or "", capture_output=True, text=True,
            timeout=timeout, env=environment, cwd=START_FOLDER,
        )
    except FileNotFoundError:
        raise KrabiceError(f"Missing program “{command[0]}”. Check with: krabice setup") from None
    except subprocess.TimeoutExpired:
        raise KrabiceError(f"{(check or 'Command failed').rstrip('.')}. Timed out after {timeout} seconds.") from None
    if check and result.returncode:
        lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
        raise KrabiceError(f"{check}\n  {lines[-1] if lines else 'No reason given'}")
    return result


def watch(title: str, command: list, why: str, stdin: str = "", timeout: int = 1800) -> tuple[int, str]:
    """Show a slow command and what it prints while it runs."""
    show_command(command, why)
    return progress.follow(title, command, {**os.environ, "PATH": PATH}, timeout, stdin, START_FOLDER)


def container(name: str) -> str:
    return f"krabice-{name}"


def inspect(name: str, why: str = "") -> dict | None:
    """What Podman knows about a krabice's container. Containers that aren't from krabice are refused."""
    result = run("podman", "container", "inspect", container(name), why=why or f"Check if “{name}” is running")
    if result.returncode:
        if "no such container" in result.stderr.lower():
            return None
        raise KrabiceError(f"No answer from Podman:\n  {result.stderr.strip()}\n  Check with: krabice setup")
    found = json.loads(result.stdout)[0]
    if found["Config"]["Labels"].get("krabice.name") != name:
        raise KrabiceError(
            f"Container {container(name)} already exists, not created by krabice. "
            "Rename or remove it, or choose another name."
        )
    return found


def inspect_any(name: str) -> dict:
    return json.loads(run("podman", "container", "inspect", container(name), why=f"Find the network of “{name}”",
                          check="Container not found").stdout)[0]


def leftover(name: str, half: str, why: str) -> bool:
    """Whether an interrupted command left a second container of this krabice, called .old or .new.
    One with that name from somebody else isn't ours, so it doesn't count."""
    result = run("podman", "container", "inspect", "--format", '{{index .Config.Labels "krabice.name"}}', container(f"{name}.{half}"), why=why)
    return result.returncode == 0 and result.stdout.strip() == name


def published_ports() -> dict[int, str]:
    """The computer's ports that containers use, and which one. A stopped one still needs its port later."""
    result = run("podman", "ps", "--all", "--format", "json", why="List the ports that containers use")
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
                 why=f"{why} (input: list of folders)", check="Couldn't change the krabice's folders")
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
                 why="List the bases for krabice", check="Couldn't list Podman's images")
    return sorted((tag for image in json.loads(result.stdout or "[]") for tag in image.get("Names") or []
                   if tag.startswith("localhost/krabice:")), key=_age)


def has_base(tag: str) -> bool:
    return run("podman", "image", "exists", tag, why="Check if the present base still exists").returncode == 0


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
    result = run("podman", "run", "--rm", "--network=none", bases[-1], "t3", "--version", why="Get the T3 version of the newest base")
    found = re.search(r"\d+\.\d+\.\d+", result.stdout)
    return ["--build-arg", f"KNOWN_T3={found[0]}"] if found and not result.returncode else []


def remove_old_bases() -> list[str]:
    """Delete the bases that no container uses any more, except the newest. Returns those still in use."""
    return [tag for tag in _bases("krabice.recipe")[:-1] if run(
        "podman", "rmi", tag, why="Delete an old base, if no krabice uses it").returncode]


def _build_base(*options: str, tell=None) -> str:
    if shutil.disk_usage(DATA if DATA.exists() else Path.home()).free < 4 * 10**9:
        raise KrabiceError("Not enough disk space for the base. About 4 GB needed.")
    bases = _bases("krabice.recipe")
    tag = _next_tag(f"localhost/krabice:{date.today():%Y%m%d}", bases)
    code, output = watch("Building the shared Debian base", [
        "podman", "build", "--layers=false", "--http-proxy=false", *options, *_known_t3(bases), "--label", f"krabice.recipe={recipe()}",
        "--tag", tag, IMAGE_FOLDER], "Build the shared base: Debian, T3 Code and small tools")
    if code:
        log = DATA / "build.log"
        write_file(log, output, "Save the output of the build")
        # install-t3 says why T3 doesn't work, up to the error of Podman itself
        if told := re.search(r"^T3 Code [\d.]+ didn't start properly.*?(?=\nT3 Code |\nError: |\Z)", output, re.M | re.S):
            raise KrabiceError("Couldn't build the base:\n  " + told[0].replace("\n", "\n  ") + f"\n  Details: {short(log)}")
        last = (output.splitlines() or ["No reason given"])[-1]
        raise KrabiceError(f"Couldn't build the base:\n  {last}\n  Check the internet connection. Details: {short(log)}")
    # The words of install-t3. They stay as they are, because every change in the image folder gives all krabice a new container.
    if tell and (about := re.findall(r"^T3 Code ([\d.]+) (?:is installed|doesn't work with this krabice yet, so ([\d.]+) stays)\.$", output, re.M)):
        newest, kept = about[-1]
        tell(f"T3 Code {newest} not supported yet, kept {kept}" if kept else f"Installed T3 Code {newest}")
    remove_old_bases()
    return tag


# An administrator in the krabice who can install packages, but can't mount, trace or reach the network rules.
REDUCED_RIGHTS = [
    "setpriv", "--bounding-set=-all,+chown,+dac_override,+fowner,+fsetid,+setuid,+setgid", "--inh-caps=-all",
]
