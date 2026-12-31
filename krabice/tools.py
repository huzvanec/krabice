"""Installing what bundles ask for, signing in, and backing up Git data."""

import getpass
import hashlib
import os
import pty
import re
import shlex
import shutil
import subprocess
import sys
import termios
import time
from contextlib import contextmanager
from fcntl import ioctl
from pathlib import Path
from struct import pack
from urllib.parse import urlsplit

from krabice import folders, network, nvidia, podman, bundles
from krabice.common import CONFIG, DATA, HOME, KrabiceError, expand, lock, short, show, size, write_file
from krabice.podman import REDUCED_RIGHTS, container, execute, run
from krabice.bundles import INSIDE, SHARED, Bundle

DEBIAN = ["deb.debian.org", "security.debian.org"]
CACHE = SHARED / "cache"
SKILLS = CONFIG / "skills"
BACKUPS = DATA / "backups"


def make(folder: Path, why: str) -> Path:
    if not folder.is_dir():
        show(why, f"> create {short(folder)}")
        folder.mkdir(parents=True, mode=0o700)
    return folder


def chosen(values) -> list[Bundle]:
    return [bundles.load(key) for key in dict.fromkeys([*values["agents"], *values["software"]["bundles"]])]


def wanted(values) -> dict:
    """What has to be installed in the container itself."""
    packages = [*values["software"]["apt"], *(package for t in chosen(values) for package in t.packages)]
    return {"packages": sorted(set(packages)), "scripts": [t.key for t in chosen(values) if t.script and not t.shared]}


def container_rules(values) -> set[str]:
    """What the chosen agents and bundles loosen in the container, all together."""
    return set().union(*(bundle.rules for bundle in chosen(values)))


def with_sites(values) -> list[Bundle]:
    """The chosen agents and bundles that need sites. A missing description is left out here, because other places report it."""
    found = []
    for key in dict.fromkeys([*values["agents"], *values["software"]["bundles"]]):
        try:
            found.append(bundles.load(key))
        except KrabiceError:
            continue
    return [bundle for bundle in found if bundle.sites]


def needed_sites(values) -> dict[str, str]:
    """The sites that the chosen agents and bundles can't work without, and which of them needs it."""
    found: dict[str, list[str]] = {}
    for bundle in with_sites(values):
        for site in bundle.sites:
            found.setdefault(site, []).append(bundle.short_name)
    return {site: ", ".join(names) for site, names in found.items()}


def closed_sites(values) -> dict[str, list[str]]:
    """What the chosen agents and bundles need, by their key, but can't reach because the internet is off.
    Sites that the owner blocked aren't part of this."""
    rules = values["network"]
    if rules["internet"]:
        return {}
    closed = {bundle.key: [site for site in bundle.sites if not any(network.entry_for(rules, kind, site) for kind in ("allowed", "blocked"))]
              for bundle in with_sites(values)}
    return {key: sites for key, sites in closed.items() if sites}


def owner_folder(bundle: Bundle, values) -> Path:
    path = values["software"]["folders"].get(bundle.key, "")
    if not path:
        raise KrabiceError(f"The bundle “{bundle.key}” needs a folder. {bundle.folder.get('help', '')}\n"
                       f"  Remove the bundle and install it again, or set it under [software.folders].")
    return folders.check_folder(expand(path), system_too=True)


def connections(values) -> list[dict]:
    """Folders of krabice itself that this krabice may see: caches, skills and shared tools."""
    # pnpm and uv link projects to the cache by its full path, so it has the computer's path in the krabice too.
    found = [(make(CACHE, "Downloaded libraries go here once, for all krabice"), CACHE, False),
             (make(SKILLS, "Put your own skills for agents here. Every krabice can read them"), INSIDE / "skills", True)]
    for bundle in chosen(values):
        if bundle.shared:
            found.append((bundle.shared_folder, bundle.inside, bundle.shared == "read"))
        if bundle.folder:
            place = owner_folder(bundle, values)
            found.append((place, place, True))
    return [{"path": str(path), "target": str(target), "readonly": readonly} for path, target, readonly in found]


def shown_connections(values) -> dict[str, bool]:
    """Their paths on the computer, and whether agents can only read them, for the owner to see. It creates and checks
    nothing, so it also works while something is missing."""
    found = {CACHE: False, SKILLS: True}
    for key in dict.fromkeys([*values["agents"], *values["software"]["bundles"]]):
        try:
            bundle = bundles.load(key)
        except KrabiceError:
            continue  # its description is missing, which the start tells
        if bundle.shared:
            found[bundle.shared_folder] = bundle.shared == "read"
        if bundle.folder and (path := values["software"]["folders"].get(key)):
            found[expand(path)] = True
        if bundle.mount_nvidia_driver:  # single files from several folders of the system
            found[bundle.inside] = True
    return {str(path): readonly for path, readonly in found.items()}


def nvidia_driver(values) -> list[dict]:
    """The files of this computer's NVIDIA driver, for the bundles that need them. They are looked up at every start, so
    the krabice always has those of the running driver."""
    if not (needed := [bundle for bundle in chosen(values) if bundle.mount_nvidia_driver]):
        return []
    files = nvidia.driver_files()
    return [{"path": str(file), "target": str(bundle.inside / name), "readonly": True, "file": True}
            for bundle in needed for name, file in files.items()]


def variables(name: str, values) -> tuple[dict, list[str]]:
    """Environment variables for T3 and its agents, and warnings. Contains logins, so never print it."""
    found, warnings, programs = {
        "npm_config_cache": CACHE / "npm",
        "PNPM_CONFIG_STORE_DIR": CACHE / "pnpm",
        "PNPM_CONFIG_ENABLE_GLOBAL_VIRTUAL_STORE": "true",
        "BUN_INSTALL_CACHE_DIR": CACHE / "bun",
        "PLAYWRIGHT_BROWSERS_PATH": CACHE / "playwright",
        "UV_CACHE_DIR": CACHE / "uv",
        "UV_LINK_MODE": "symlink",
        "PIP_CACHE_DIR": CACHE / "pip",
        "GRADLE_USER_HOME": CACHE / "gradle/krabice" / name,
    }, [], []
    places = values["software"]["folders"]
    places = {key: str(expand(path)) for key, path in places.items()}
    for bundle in chosen(values):
        found |= {key: bundle.fill(value, places) for key, value in bundle.env.items()}
        programs += [bundle.fill(path, places) for path in bundle.path]
        if bundle.login and not bundle.secret.exists():
            warnings.append(f"{bundle.name} isn't signed in. Sign in with: krabice agents sign-in {bundle.key}")
        elif bundle.login:
            found[bundle.login["variable"]] = bundle.secret.read_text().strip()
    found["PATH"] = ":".join([*programs, "/usr/local/bin:/usr/bin:/bin"])
    return {key: str(value) for key, value in found.items()}, warnings


def about(values) -> str:
    """The instructions for agents, with what the chosen agents and bundles add."""
    texts = [(podman.IMAGE_FOLDER / "about.md").read_text(), *(bundle.about for bundle in chosen(values))]
    return "".join(f"{text.strip()}\n" for text in texts if text.strip())


def home_files(values) -> dict:
    found = {}
    for bundle in chosen(values):
        for path, what in bundle.home.items():
            if what == "skills":
                found[path] = {"link": str(INSIDE / "skills")}
            elif what == "about":
                found[path] = {"link": "/etc/krabice/about.md"}
            else:
                found[path] = {"text": (bundle.place / what).read_text()}
    return found


# ---------------------------------------------------------------- installing

def set_network(name: str, rules: dict, extra: list[str] = (), why: str = "") -> None:
    """Load the firewall and restart the krabice's DNS server. The agent can change neither."""
    process = podman.inspect_any(name)["State"]["Pid"]
    nft = ["podman", "unshare", "nsenter", "-t", process, "-n", "nft"]
    listing = run(*nft, "-j", "list", "sets", why=f"Which addresses of allowed sites does “{name}” know? Their connections stay open").stdout
    text = network.firewall(rules, network.computer_addresses(), list(extra), network.known_addresses(listing))
    run(*nft, "-f", "-", stdin=text,
        why=f"{why or f'Limit what “{name}” can reach'}. The input is the network rules", check="The network rules couldn't be set.")
    # With “allow_systemd”, the agent can stop everything in its own control groups, so the name server isn't in one.
    execute(name, "sh", "-c", "{ echo $$ > /sys/fs/cgroup/root/cgroup.procs; } 2>/dev/null; exec krabice-dns", stdin=network.resolver(rules, list(extra)), network=True,
            why=f"Start the name server of “{name}”. The input is the allowed and blocked sites",
            check="The krabice's DNS server couldn't be started.")


def started(process: int) -> str:
    """When a process started. With its number this is unique, because numbers are used again."""
    try:
        return Path(f"/proc/{process}/stat").read_text().rpartition(")")[2].split()[19]
    except OSError:
        return ""


def remove_workshop(name: str, owner: str) -> None:
    """Remove a short-lived container whose krabice command was killed."""
    process, _, since = owner.partition("-")
    if process.isdecimal() and since and started(int(process)) != since:
        run("podman", "rm", "--force", "--time", "0", name, why="A krabice command was killed and left this short-lived container. Remove it")


@contextmanager
def workshop(mounts: list[tuple[Path, Path, bool]], environment: dict, why: str):
    """A short-lived container for installing agents and signing in. It sees no project and no krabice."""
    name = f"workshop.{os.getpid()}"
    owner = f"{os.getpid()}-{started(os.getpid())}"
    options = [part for source, target, readonly in mounts for part in (
        "--mount", f"type=bind,source={source},destination={target}" + (",ro=true" if readonly else ""))]
    for key, value in environment.items():
        options += ["--env", f"{key}={value}"]
    run("podman", "run", "--detach", "--rm", "--name", container(name), "--label", f"krabice.workshop={owner}", "--userns=keep-id",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--init", "--http-proxy=false", "--log-driver=none",
        "--network=pasta", "--dns=127.0.0.1", "--tmpfs", "/run/krabice:rw,mode=0755", "--env", "HOME=/tmp",
        "--workdir", "/tmp", *options, podman.base_image(), "sleep", "infinity",
        why=f"{why}, in a short-lived container that sees none of your projects",
        check="A container for the installation couldn't be started.")
    try:
        set_network(name, network.PUBLIC_ONLY)
        yield name
    finally:
        run("podman", "rm", "--force", "--time", "0", container(name), why="The short-lived container isn't needed any more")


def fill(bundle: Bundle, agreed: bool = False) -> None:
    """Prepare the folder that all krabice share. This happens once per bundle."""
    if bundle.shared and not bundle.shared_folder.exists():
        with lock(".shared"):  # another krabice may be preparing the same folder right now
            _fill(bundle, agreed)


def renew(bundle: Bundle) -> None:
    """Install the newest version for all krabice. The old one stays in use if that fails."""
    with lock(".shared"):
        _fill(bundle, True, renew=True)


def _fill(bundle: Bundle, agreed: bool, renew: bool = False) -> None:
    target = bundle.shared_folder
    if target.exists() and not renew:
        return
    if bundle.agree and not agreed:
        raise KrabiceError(f"{bundle.agree}\n  Agree by installing it with: krabice <name> bundle install {bundle.key}")
    if not bundle.script:
        make(target, f"{bundle.name} stores its files here once, for all krabice")
        return
    # An installer writes what it installed to .version, and ends with 10 if there is nothing newer.
    script, installed = hashlib.sha256(bundle.script_text.encode()).hexdigest()[:16], ""
    if (target / ".version").is_file() and (target / ".script").is_file() and (target / ".script").read_text() == script:
        installed = (target / ".version").read_text().strip()
    staging = SHARED / f".{bundle.key}.new"
    if staging.exists():
        shutil.rmtree(staging)
    make(staging, f"{bundle.name} is prepared here first, so a failed download changes nothing")
    with workshop([(staging, bundle.inside, False)], {"SHARED": str(bundle.inside), "INSTALLED": installed}, f"Install {bundle.name}") as name:
        code, output = podman.watch(
            f"{'Updating' if renew else 'Installing'} {bundle.name} (shared)", ["podman", "exec", "--interactive", container(name), "sh"],
            f"Download {bundle.name}. The input is the script {short(bundle.place / bundle.script)}", stdin=bundle.script_text)
    if code == 10 and installed:
        show(f"There is no newer version of {bundle.name}", f"> delete {short(staging)}")
        shutil.rmtree(staging)
        return
    if code:
        shutil.rmtree(staging)
        raise KrabiceError(f"{bundle.name} couldn't be installed:\n  {(output.splitlines() or ['no reason given'])[-1]}")
    write_file(staging / ".script", script, f"Remember which installer {bundle.name} came from")
    old = SHARED / f".{bundle.key}.old"
    if old.exists():
        shutil.rmtree(old)
    if target.exists():
        target.rename(old)
    staging.rename(target)
    show(f"{bundle.name} is complete, so all krabice can use it", f"> {'replace' if old.exists() else 'create'} {short(target)}")
    if old.exists():
        shutil.rmtree(old)


def admin(name: str, file_rights: bool = False) -> list[str]:
    """With `file_rights`, it may also give programs rights of their own."""
    rights = [part + ",+setfcap" if file_rights and part.startswith("--bounding-set") else part for part in REDUCED_RIGHTS]
    return ["podman", "exec", "--interactive", "--user", "0", "--privileged", container(name), *rights]


def _sources(packages: list[str]) -> dict[str, str]:
    """Where packages come from that Debian doesn't have: the text for apt, and the site."""
    found = {}
    for bundle in map(bundles.load, bundles.keys("bundles")):
        if bundle.source and set(bundle.packages) & set(packages):
            found[bundle.apt_source] = urlsplit(bundle.source["url"]).hostname
    return found


def install_sites(packages: list[str], scripts: list[str]) -> list[str]:
    """What has to be reachable while this is installed."""
    return [*DEBIAN, *_sources(packages).values(), *(site for key in scripts for site in bundles.load(key).sites)]


@contextmanager
def _with_sources(name: str, packages: list[str]):
    """Let apt know other package sources, only while it needs them."""
    text, file = "\n".join(_sources(packages)), "/etc/apt/sources.list.d/krabice.sources"
    if text:
        run(*admin(name), "sh", "-c", f"cat > {file}", stdin=text, check="The package source couldn't be added.",
            why=f"These packages come from {', '.join(sorted(set(_sources(packages).values())))}. The input is that source and its key")
    try:
        yield
    finally:
        if text:
            run(*admin(name), "rm", "-f", file, why="That source isn't needed any more")


def package_size(name: str, packages: list[str]) -> str:
    """What apt says about the size, or an error if a package doesn't exist."""
    with _with_sources(name, packages):
        result = run(*admin(name), "krabice-install", "--size", *packages, timeout=180,
                     why=f"How large is {', '.join(packages)}? This installs nothing")
    if errors := [line[3:] for line in result.stdout.splitlines() if line.startswith("E: ") and "Abort" not in line]:
        raise KrabiceError(f"Debian can't install this: {'; '.join(dict.fromkeys(errors))}")
    if result.returncode:
        raise KrabiceError(f"Debian's package list couldn't be loaded:\n  {result.stderr.strip()[-300:]}")
    found = re.search(r"([\d.,]+) (\w?)B of additional disk space", result.stdout)
    return size(round(float(found[1].replace(",", "")) * {"k": 1e3, "M": 1e6, "G": 1e9}.get(found[2], 1))) if found else "no extra space"


def install(name: str, what: dict, values) -> None:
    """Install packages and run scripts in a running container."""
    if what["packages"]:
        with _with_sources(name, what["packages"]):
            code, output = podman.watch(f"Installing {', '.join(what['packages'][:3])}{' and more' * (len(what['packages']) > 3)}",
                                        [*admin(name), "krabice-install", *what["packages"]], f"Install packages in “{name}”")
        if code:
            errors = [line for line in output.splitlines() if line.startswith("E:")] or output.splitlines()[-1:]
            raise KrabiceError("The packages couldn't be installed:\n  " + "\n  ".join(errors))
    for key in what["scripts"]:
        bundle = bundles.load(key)
        exports = "".join(f"export {k}='{v}'\n" for k, v in bundle.env.items() if "'" not in v)
        code, output = podman.watch(f"Installing {bundle.name}", [*admin(name, "allow_setuid_programs" in bundle.rules), "sh"],
                                    f"Install {bundle.name}. The input is the script {short(bundle.place / bundle.script)}",
                                    stdin=exports + bundle.script_text)
        if code:
            raise KrabiceError(f"{bundle.name} couldn't be installed:\n  {(output.splitlines() or ['no reason given'])[-1]}")


# ---------------------------------------------------------------- signing in

def sign_in(bundle: Bundle) -> None:
    """Run the agent's own sign-in, and keep only the token it prints."""
    fill(bundle)
    programs = ":".join(bundle.fill(path, {}) for path in bundle.path)
    environment = {key: bundle.fill(value, {}) for key, value in bundle.env.items()}
    environment["PATH"] = f"{programs}:/usr/local/bin:/usr/bin:/bin"
    with workshop([(bundle.shared_folder, bundle.inside, True)], environment, f"Sign in to {bundle.name}") as name:
        command = ["podman", "exec", "--interactive", "--tty", container(name), *bundle.login["command"]]
        podman.show_command(command, f"{bundle.name}'s own sign-in. krabice keeps the token it prints at the end")
        secret = _read_secret(command, bundle.login["pattern"])
    if not secret:
        raise KrabiceError(f"{bundle.name} wasn't signed in. Try again with: krabice agents sign-in {bundle.key}")
    make(bundle.secret.parent, f"Only your user can open this folder. It holds the sign-in for {bundle.name}")
    write_file(bundle.secret, secret, f"Store the token of {bundle.name} for all krabice that may use it")


def sign_out(bundle: Bundle) -> None:
    show(f"Forget the sign-in for {bundle.name}", f"> delete {short(bundle.secret)}")
    bundle.secret.unlink()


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

def _label(project: str) -> str:
    """The start of the names of a project's backup files."""
    return f"{Path(project).name}-{hashlib.sha256(project.encode()).hexdigest()[:6]}"


def backups(name: str, projects) -> list[dict]:
    """The saved commits of each project, the newest first. `projects` are the known ones, by path."""
    known, found = {_label(project): short(project) for project in projects}, []
    for file in reversed(_oldest_first((BACKUPS / name).glob("*.bundle"))):
        label = file.stem.rsplit("-", 2)[0]
        found.append({"project": known.get(label, label.rpartition("-")[0]), "file": file, "size": file.stat().st_size, "time": file.stat().st_mtime})
    return sorted(found, key=lambda one: one["project"])


def _oldest_first(files) -> list[Path]:
    """By when they were written. The local time in their names jumps back in another time zone, and when summer time ends."""
    return sorted(files, key=lambda file: (file.stat().st_mtime_ns, file.name))


def t3_backups(name: str) -> list[dict]:
    """T3's conversations from before the last updates, the newest first."""
    return [{"file": file, "size": file.stat().st_size, "time": file.stat().st_mtime} for file in reversed(_oldest_first((BACKUPS / name).glob("t3-*.tar.gz")))]


def back_up(name: str, values, notes: dict) -> tuple[dict, list[str]]:
    """Save each project's commits as one file where no krabice can reach it. Git runs inside the krabice,
    because a project's Git settings can start programs."""
    done, warnings = dict(notes), []
    for folder in values.folders:
        if folder["readonly"]:
            continue
        for project in folders.repositories(Path(folder["path"])):
            refs = execute(name, "git", "-C", project, "show-ref", "--head", why=f"Are there new commits in {short(project)} to back up?")
            if not refs.stdout.strip():
                continue  # no commits yet
            state = hashlib.sha256(refs.stdout.encode()).hexdigest()[:16]
            label = _label(str(project))
            target = BACKUPS / name
            if done.get(str(project)) == state and any(target.glob(f"{label}-*.bundle")):
                continue
            make(target, f"Backups of “{name}”. No krabice can see this folder")
            file = target / f"{label}-{time.strftime('%Y%m%d-%H%M%S')}.bundle"
            command = ["podman", "exec", container(name), "git", "-C", str(project), "bundle", "create", "--quiet", "-", "--all", "HEAD"]
            show(f"Back up the commits of {short(project)}", f"$ {shlex.join(command)} > {short(file)}")
            unfinished = file.with_suffix(".part")
            with open(os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as output:
                result = subprocess.run(command, stdout=output, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, cwd=podman.START_FOLDER)
            if result.returncode:
                unfinished.unlink()
                warnings.append(f"The Git data of {short(project)} couldn't be backed up.")
                continue
            unfinished.rename(file)
            done[str(project)] = state
    forget_backups(name, values["backup_keep"])
    return done, warnings


def too_many_backups(name: str, keep: int) -> list[Path]:
    """The oldest Git backups of each project, beyond the number to keep."""
    projects: dict[str, list[Path]] = {}
    for file in _oldest_first((BACKUPS / name).glob("*.bundle")):
        projects.setdefault(file.stem.rsplit("-", 2)[0], []).append(file)
    return [file for files in projects.values() for file in files[:-keep]]


def forget_backups(name: str, keep: int) -> None:
    for old in too_many_backups(name, keep):
        show(f"Keep only the last {keep} Git backups of each project", f"> delete {short(old)}")
        old.unlink()


# T3's data without what is large and can be made again. Working copies are in the projects' Git data,
# except uncommitted changes.
RESTORED, FAILED = "userdata.restored", "userdata.failed"  # only there while a backup is restored
NOT_IN_BACKUP = ("worktrees", "caches", "userdata/logs", "userdata/provider-processes", RESTORED, FAILED)
KEEP_T3_BACKUPS = 2


def back_up_t3(name: str, folder: Path) -> Path:
    """Save T3's conversations and settings of a stopped krabice."""
    target = make(BACKUPS / name, f"Backups of “{name}”. No krabice can see this folder")
    file, unfinished = target / f"t3-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz", target / "t3.part"
    run("tar", "--create", "--gzip", "--file", unfinished, "--directory", folder, *(f"--exclude=./{path}" for path in NOT_IN_BACKUP), ".",
        why=f"Back up T3's conversations and settings of “{name}”", timeout=900, check="T3's data couldn't be backed up.")
    unfinished.chmod(0o600)
    with open(unfinished) as written:
        os.fsync(written.fileno())  # a new T3 may convert the data right after this
    unfinished.rename(file)
    for old in _oldest_first(target.glob("t3-*.tar.gz"))[:-KEEP_T3_BACKUPS]:
        show(f"Keep only the last {KEEP_T3_BACKUPS} of these backups", f"> delete {short(old)}")
        old.unlink()
    return file


def delete_t3_backups(name: str) -> None:
    """A deleted krabice's conversations go everywhere. The Git backups stay, because they are the owner's commits."""
    folder = BACKUPS / name
    try:
        for file in (*_oldest_first(folder.glob("t3-*.tar.gz")), *folder.glob("t3.part")):  # the last one is left by an interrupted backup
            file.unlink()
            show(f"Delete the saved conversations of “{name}” too", f"> delete {short(file)}")
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            show("No Git backups are in this folder", f"> delete {short(folder)}")
    except OSError as error:
        raise KrabiceError(f"The saved conversations in {short(folder)} couldn't be deleted: {error.strerror}. Delete the krabice again.") from None


def restore_t3(file: Path, folder: Path) -> None:
    """Put T3's data back as it was. It is unpacked completely before anything is replaced, and the backup stays,
    so this can be done again after a crash. Agents can write in this folder, so nothing here follows a link."""
    fresh, aside = folder / RESTORED, folder / FAILED
    _discard(fresh, "An earlier try to restore the backup was interrupted. Start again")
    make(fresh, "Unpack the backup here first, so a problem changes nothing")
    run("tar", "--extract", "--gzip", "--file", file, "--directory", fresh, timeout=900, why="Bring back T3's conversations and settings from the backup",
        check=f"T3's data couldn't be restored from {short(file)}. Make sure that there is free disk space, and try again.")
    os.sync()
    _discard(aside, "An earlier try left this, and the backup is complete")
    make(aside, "The data of the version that failed goes here")
    for part in sorted({"userdata", *os.listdir(fresh)} - {RESTORED, FAILED}):
        if os.path.lexists(folder / part):
            if (folder / part).lstat().st_uid != os.getuid():
                continue  # somebody made it in the root shell, so it isn't T3's
            show("", f"> move {short(folder / part)} to {short(aside / part)}")
            (folder / part).rename(aside / part)
        if os.path.lexists(fresh / part):
            show("", f"> move {short(fresh / part)} to {short(folder / part)}")
            (fresh / part).rename(folder / part)
    for left in (aside, fresh):
        _discard(left, "The backup is restored, so this can go")


def _discard(folder: Path, why: str) -> None:
    """Delete something in a krabice's own data. Its administrator may have made files there that only root may delete."""
    if os.path.lexists(folder):
        run("unshare", "--user", "--map-auto", "--map-root-user", "--mount", "rm", "-rf", "--one-file-system", "--", folder,
            timeout=600, why=why, check=f"{short(folder)} couldn't be deleted.")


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
        show(f"Only “{name}” used this Gradle folder", f"> delete {short(CACHE / 'gradle/krabice' / name)}")
    except OSError:
        pass  # this krabice never used Gradle, or somebody replaced the folder
    finally:
        os.close(parent)
