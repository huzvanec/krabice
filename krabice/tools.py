"""Installing what templates ask for, signing in, and backing up Git data."""

import getpass
import hashlib
import os
import pty
import re
import shutil
import subprocess
import sys
import termios
import time
from contextlib import contextmanager
from fcntl import ioctl
from pathlib import Path
from struct import pack

from krabice import folders, network, podman, templates
from krabice.common import CONFIG, DATA, HOME, KrabiceError, expand, lock, short, show, write_file
from krabice.podman import REDUCED_RIGHTS, container, execute, run
from krabice.templates import INSIDE, SHARED, Template

DEBIAN = ["deb.debian.org", "security.debian.org"]
CACHE = SHARED / "cache"
SKILLS = CONFIG / "skills"
BACKUPS = DATA / "backups"
KEEP_BACKUPS = 5


def make(folder: Path) -> Path:
    if not folder.is_dir():
        show(f"# create {short(folder)}")
        folder.mkdir(parents=True, mode=0o700)
    return folder


def chosen(values) -> list[Template]:
    return [templates.load(key) for key in dict.fromkeys(values["tools"]["templates"])]


def wanted(values) -> dict:
    """What has to be installed in the container itself."""
    packages = [*values["tools"]["apt"], *(package for t in chosen(values) for package in t.packages)]
    return {"packages": sorted(set(packages)), "scripts": [t.key for t in chosen(values) if t.script and not t.shared]}


def sites(values) -> list[str]:
    """What the templates need in the network mode “selected”."""
    return list(dict.fromkeys(site for t in chosen(values) for site in t.sites))


def owner_folder(template: Template, values) -> Path:
    path = values["tools"]["folders"].get(template.key, "")
    if not path:
        raise KrabiceError(f"The template “{template.key}” needs a folder. {template.folder.get('help', '')}\n"
                       f"  Remove the template and install it again, or set it under [tools.folders].")
    return folders.check_folder(expand(path), system_too=True)


def connections(values) -> list[dict]:
    """Folders of krabice itself that this krabice may see: caches, skills and shared tools."""
    # pnpm and uv link projects to the cache by its full path, so it has the computer's path in the krabice too.
    found = [(make(CACHE), CACHE, False), (make(SKILLS), INSIDE / "skills", True)]
    for template in chosen(values):
        if template.shared:
            found.append((template.shared_folder, template.inside, template.shared == "read"))
        if template.folder:
            place = owner_folder(template, values)
            found.append((place, place, True))
    return [{"path": str(path), "target": str(target), "readonly": readonly} for path, target, readonly in found]


def variables(name: str, values) -> tuple[dict, list[str]]:
    """Environment variables for T3 and its agents, and warnings. Contains logins, so never print it."""
    found, warnings, programs = {
        "npm_config_cache": CACHE / "npm",
        "PNPM_CONFIG_STORE_DIR": CACHE / "pnpm",
        "PNPM_CONFIG_ENABLE_GLOBAL_VIRTUAL_STORE": "true",
        "UV_CACHE_DIR": CACHE / "uv",
        "UV_LINK_MODE": "symlink",
        "PIP_CACHE_DIR": CACHE / "pip",
        "GRADLE_USER_HOME": CACHE / "gradle/krabice" / name,
    }, [], []
    places = values["tools"]["folders"]
    places = {key: str(expand(path)) for key, path in places.items()}
    for template in chosen(values):
        found |= {key: template.fill(value, places) for key, value in template.env.items()}
        programs += [template.fill(path, places) for path in template.path]
        if template.login and not template.secret.exists():
            warnings.append(f"{template.name} isn't signed in. Sign in with: krabice setup")
        elif template.login:
            found[template.login["variable"]] = template.secret.read_text().strip()
    found["PATH"] = ":".join([*programs, "/usr/local/bin:/usr/bin:/bin"])
    return {key: str(value) for key, value in found.items()}, warnings


def home_files(values) -> dict:
    found = {}
    for template in chosen(values):
        for path, what in template.home.items():
            if what == "skills":
                found[path] = {"link": str(INSIDE / "skills")}
            elif what == "about":
                found[path] = {"link": "/etc/krabice/about.md"}
            else:
                found[path] = {"text": (template.source / what).read_text()}
    return found


# ---------------------------------------------------------------- installing

def set_network(name: str, rules: dict, extra: list[str] = ()) -> None:
    """Load the firewall and restart the krabice's DNS server. The agent can change neither."""
    process = podman.inspect_any(name)["State"]["Pid"]
    text = network.firewall(rules, network.computer_addresses(), list(extra))
    run("podman", "unshare", "nsenter", "-t", process, "-n", "nft", "-f", "-", stdin=text, note="with the network rules",
        check="The network rules couldn't be set.")
    execute(name, "krabice-dns", stdin=network.resolver(rules, list(extra)), note="with the allowed and blocked sites",
            network=True, check="The krabice's DNS server couldn't be started.")


@contextmanager
def workshop(mounts: list[tuple[Path, Path, bool]], environment: dict):
    """A short-lived container for installing agents and signing in. It sees no project and no krabice."""
    name = f"workshop.{os.getpid()}"
    options = [part for source, target, readonly in mounts for part in (
        "--mount", f"type=bind,source={source},destination={target}" + (",ro=true" if readonly else ""))]
    for key, value in environment.items():
        options += ["--env", f"{key}={value}"]
    run("podman", "run", "--detach", "--rm", "--name", container(name), "--label", "krabice.workshop=1", "--userns=keep-id",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--init", "--http-proxy=false", "--log-driver=none",
        "--network=pasta", "--dns=127.0.0.1", "--tmpfs", "/run/krabice:rw,mode=0755", "--env", "HOME=/tmp",
        "--workdir", "/tmp", *options, podman.base_image(), "sleep", "infinity",
        check="A container for the installation couldn't be started.")
    try:
        set_network(name, {"mode": "internet", "whitelist": [], "blacklist": []})
        yield name
    finally:
        run("podman", "rm", "--force", "--time", "0", container(name))


def fill(template: Template, agreed: bool = False) -> None:
    """Prepare the folder that all krabice share. This happens once per template."""
    if template.shared and not template.shared_folder.exists():
        with lock("shared"):  # another krabice may be preparing the same folder right now
            _fill(template, agreed)


def renew(template: Template) -> None:
    """Install the newest version for all krabice. The old one stays in use if that fails."""
    with lock("shared"):
        _fill(template, True, renew=True)


def _fill(template: Template, agreed: bool, renew: bool = False) -> None:
    target = template.shared_folder
    if target.exists() and not renew:
        return
    if template.agree and not agreed:
        raise KrabiceError(f"{template.agree}\n  Agree by installing it with: krabice <name> install template {template.key}")
    if not template.script:
        make(target)
        return
    staging = SHARED / f".{template.key}.new"
    if staging.exists():
        shutil.rmtree(staging)
    make(staging)
    with workshop([(staging, template.inside, False)], {"SHARED": str(template.inside)}) as name:
        code, output = podman.watch(
            f"Installing {template.name} for all krabice", ["podman", "exec", "--interactive", container(name), "sh"],
            stdin=template.script_text, note=f"with {short(template.source / template.script)}")
    if code:
        shutil.rmtree(staging)
        raise KrabiceError(f"{template.name} couldn't be installed:\n  {(output.splitlines() or ['no reason given'])[-1]}")
    old = SHARED / f".{template.key}.old"
    if old.exists():
        shutil.rmtree(old)
    if target.exists():
        target.rename(old)
    staging.rename(target)
    show(f"# {'replace' if old.exists() else 'create'} {short(target)}")
    if old.exists():
        shutil.rmtree(old)


def admin(name: str) -> list[str]:
    return ["podman", "exec", "--interactive", "--user", "0", "--privileged", container(name), *REDUCED_RIGHTS]


def package_size(name: str, packages: list[str]) -> str:
    """What apt says about the size, or an error if a package doesn't exist."""
    result = run(*admin(name), "krabice-install", "--size", *packages, timeout=180)
    if errors := [line[3:] for line in result.stdout.splitlines() if line.startswith("E: ") and "Abort" not in line]:
        raise KrabiceError(f"Debian can't install this: {errors[0]}")
    if result.returncode:
        raise KrabiceError(f"Debian's package list couldn't be loaded:\n  {result.stderr.strip()[-300:]}")
    size = re.search(r"([\d.,]+ \w?B) of additional disk space", result.stdout)
    return size[1] if size else "no extra space"


def install(name: str, what: dict, values) -> None:
    """Install packages and run scripts in a running container."""
    if what["packages"]:
        code, output = podman.watch(f"Installing {', '.join(what['packages'][:3])}{' and more' * (len(what['packages']) > 3)}",
                                    [*admin(name), "krabice-install", *what["packages"]])
        if code:
            errors = [line for line in output.splitlines() if line.startswith("E:")] or output.splitlines()[-1:]
            raise KrabiceError("The packages couldn't be installed:\n  " + "\n  ".join(errors))
    for key in what["scripts"]:
        template = templates.load(key)
        exports = "".join(f"export {k}='{v}'\n" for k, v in template.env.items() if "'" not in v)
        code, output = podman.watch(f"Installing {template.name}", [*admin(name), "sh"], stdin=exports + template.script_text,
                                    note=f"with {short(template.source / template.script)}")
        if code:
            raise KrabiceError(f"{template.name} couldn't be installed:\n  {(output.splitlines() or ['no reason given'])[-1]}")


# ---------------------------------------------------------------- signing in

def sign_in(template: Template) -> None:
    """Run the agent's own sign-in, and keep only the token it prints."""
    fill(template)
    programs = ":".join(template.fill(path, {}) for path in template.path)
    environment = {key: template.fill(value, {}) for key, value in template.env.items()}
    environment["PATH"] = f"{programs}:/usr/local/bin:/usr/bin:/bin"
    with workshop([(template.shared_folder, template.inside, True)], environment) as name:
        command = ["podman", "exec", "--interactive", "--tty", container(name), *template.login["command"]]
        podman.show_command(command)
        secret = _read_secret(command, template.login["pattern"])
    if not secret:
        raise KrabiceError(f"{template.name} wasn't signed in. Try again with: krabice setup")
    make(template.secret.parent)
    write_file(template.secret, secret)


def _read_secret(command: list[str], pattern: str) -> str:
    """Show the sign-in as usual, and pick the token out of what it prints."""
    seen = bytearray()

    def read(terminal):
        if not seen:  # a wide terminal, so the token stays on one line
            rows = os.get_terminal_size().lines if sys.stdout.isatty() else 40
            ioctl(terminal, termios.TIOCSWINSZ, pack("HHHH", rows, 200, 0, 0))
        data = os.read(terminal, 4096)
        seen.extend(data)
        return data

    pty.spawn(command, read)
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", seen.decode(errors="replace"))
    if found := re.findall(pattern, text):
        return found[-1]
    typed = getpass.getpass("krabice didn't recognise the token. Paste it here (it stays hidden), or press Enter to stop: ")
    found = re.search(pattern, re.sub(r"\s", "", typed))
    return found[0] if found else ""


# ---------------------------------------------------------------- Git backups

def back_up(name: str, values, notes: dict) -> tuple[dict, list[str]]:
    """Save each project's commits as a bundle where no krabice can reach it. Git runs inside the krabice,
    because a project's Git settings can start programs."""
    done, warnings = dict(notes), []
    for folder in values.folders:
        if folder["readonly"]:
            continue
        for project in folders.repositories(Path(folder["path"])):
            refs = execute(name, "git", "-C", project, "show-ref", "--head")
            if not refs.stdout.strip():
                continue  # no commits yet
            state = hashlib.sha256(refs.stdout.encode()).hexdigest()[:16]
            label = f"{project.name}-{hashlib.sha256(str(project).encode()).hexdigest()[:6]}"
            target = BACKUPS / name
            if done.get(str(project)) == state and any(target.glob(f"{label}-*.bundle")):
                continue
            make(target)
            file = target / f"{label}-{time.strftime('%Y%m%d-%H%M%S')}.bundle"
            command = ["podman", "exec", container(name), "git", "-C", str(project), "bundle", "create", "--quiet", "-", "--all", "HEAD"]
            podman.show_command(command, f"> {short(file)}")
            unfinished = file.with_suffix(".part")
            with open(os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as output:
                result = subprocess.run(command, stdout=output, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            if result.returncode:
                unfinished.unlink()
                warnings.append(f"The Git data of {short(project)} couldn't be backed up.")
                continue
            unfinished.rename(file)
            done[str(project)] = state
            for old in sorted(target.glob(f"{label}-*.bundle"))[:-KEEP_BACKUPS]:
                show(f"# delete {short(old)}")
                old.unlink()
    return done, warnings


# T3's data without what is large and can be made again. Working copies are in the projects' Git data,
# except uncommitted changes.
NOT_IN_BACKUP = ("worktrees", "caches", "userdata/logs", "userdata/provider-processes")
KEEP_T3_BACKUPS = 2


def back_up_t3(name: str, folder: Path) -> Path:
    """Save T3's conversations and settings of a stopped krabice."""
    target = make(BACKUPS / name)
    file = target / f"t3-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    run("tar", "--create", "--gzip", "--file", file, "--directory", folder, *(f"--exclude=./{path}" for path in NOT_IN_BACKUP), ".",
        timeout=900, check="T3's data couldn't be backed up.")
    file.chmod(0o600)
    for old in sorted(target.glob("t3-*.tar.gz"))[:-KEEP_T3_BACKUPS]:
        show(f"# delete {short(old)}")
        old.unlink()
    return file


def restore_t3(file: Path, folder: Path) -> None:
    """Put T3's data back as it was. The failed version's data is moved aside until that worked."""
    aside = folder / "userdata.failed"
    show(f"# move {short(folder / 'userdata')} to {short(aside)}")
    (folder / "userdata").rename(aside)
    run("tar", "--extract", "--gzip", "--file", file, "--directory", folder, timeout=900, check="T3's data couldn't be restored.")
    show(f"# delete {short(aside)}")
    shutil.rmtree(aside)


def remove_gradle_folder(name: str) -> None:
    """Delete a krabice's Gradle folder. Agents can write next to it, so never follow a link on the way."""
    parent = os.open(HOME, os.O_PATH | os.O_DIRECTORY) if CACHE.is_relative_to(HOME) else os.open("/", os.O_PATH)
    parts = (CACHE / "gradle/krabice").relative_to(HOME if CACHE.is_relative_to(HOME) else "/").parts
    try:
        for part in parts:
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = following
        shutil.rmtree(name, dir_fd=parent)
        show(f"# delete {short(CACHE / 'gradle/krabice' / name)}")
    except OSError:
        pass  # this krabice never used Gradle, or somebody replaced the folder
    finally:
        os.close(parent)
