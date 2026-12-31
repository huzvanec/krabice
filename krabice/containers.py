"""Creating, opening, changing, stopping and deleting krabice.

The commands and the screen both call the functions in this file.
"""

import errno
import hashlib
import http.client
import json
import os
import re
import shlex
import socket
import sqlite3
import stat
import sys
import time
import zoneinfo
from collections.abc import Sequence
from contextlib import contextmanager
from pathlib import Path

from krabice import folders, mounts, network, nvidia, podman, progress, settings, bundles, tools
from krabice.common import (
    DATA, HOME, PACKAGE, RUNTIME, KrabiceError, data_folder, check_new_name, expand, listed, lock, settings_file, short, show, write_file,
)
from krabice.image import krabice_idle
from krabice.podman import container, execute, leftover, run

HERE = Path(__file__).parent
FIRST_PORT = 4101


# ---------------------------------------------------------------- what is known about a krabice

def home(name: str) -> Path:
    return data_folder(name) / "home"


def t3_data(name: str) -> Path:
    return data_folder(name) / "t3"


def must_exist(name: str) -> None:
    if name not in settings.names():
        raise KrabiceError(f"There is no krabice called “{name}”. See all krabice with: krabice list")


def state(name: str) -> dict:
    """Small notes krabice keeps for itself, out of the agent's reach."""
    try:
        return json.loads((data_folder(name) / "state.json").read_text())
    except (OSError, ValueError):
        return {}


NOTES = {"installed": "installed software", "backups": "backed up commits", "projects": "projects in T3",
         "t3_settings": "first settings of T3", "t3_name": "T3's name", "t3_theme": "T3's theme",
         "outside_git": "protected Git projects outside your home",
         "container_rules": "restrictions you agreed to loosen",
         "closed_sites": "blocked sites you know about",
         "driver_places": "places for files of the NVIDIA driver",
         "replaced": "state of the old container"}


def note(name: str, **changes) -> None:
    """Add to the notes. None removes one."""
    before = state(name)
    if any(before.get(key) != value for key, value in changes.items()):
        after = {key: value for key, value in {**before, **changes}.items() if value is not None}
        write_file(data_folder(name) / "state.json", json.dumps(after),
                   f"Save notes about “{name}”: {', '.join(NOTES[key] for key in changes)}")


def is_open(name: str, info: dict | None) -> bool:
    """Running, with folders and network rules in place and T3 allowed to start. A new container whose first
    start was interrupted doesn't count, so the next command starts it again and checks it."""
    return bool(info and info["State"]["Running"]) and "replaced" not in state(name) and execute(
        name, "test", "-e", "/run/krabice/start", why=f"Check if “{name}” has started completely").returncode == 0


def address(name: str, port: int) -> str:
    return f"http://{name}.localhost:{port}"


def busy_agents(name: str) -> int | None:
    """How many agents are working or waiting for an answer. None if that isn't clear."""
    database = t3_data(name) / "userdata" / "statev2.sqlite"
    try:
        if not stat.S_ISREG(os.lstat(database).st_mode):
            return None
        return krabice_idle.busy_agents(database)
    except FileNotFoundError:
        return 0
    except sqlite3.Error:
        return None


def check_t3_data(name: str) -> None:
    """After an update: can krabice still read T3's data of this krabice?"""
    for left in reversed(range(10)):
        try:
            return krabice_idle.check(t3_data(name) / "userdata" / "statev2.sqlite")
        except sqlite3.Error as error:
            if not left:
                raise KrabiceError(f"The new T3 stores its data in a way that krabice can't read yet: {error}") from None
            time.sleep(0.5)  # T3 may still be preparing it


def idle_note(name: str) -> dict:
    """What the script in the krabice noted last: until when it runs, or why it stopped. The agent can
    write there too, so nothing in it is trusted."""
    try:
        file = os.open(t3_data(name) / "krabice-status.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with open(file, "rb") as opened:
            found = json.loads(opened.read(4096))
        times = {key: found[key] for key in ("idle_since", "stops_at", "stopped") if 0 <= int(found.get(key, -1)) < 2**33}
        return {**times, "why": str(found.get("why", "")), "busy": str(found.get("busy", ""))}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min" if minutes < 120 else f"{round(minutes / 60)} h"


def _status(name: str) -> tuple[str, str]:
    """A word for the kind of status, and the text to show."""
    if agents := busy_agents(name):
        return "busy", f"{agents} agent{'s' if agents > 1 else ''} busy"
    found, now = idle_note(name), time.time()
    if found.get("busy") == "page":
        return "running", "T3 is open"
    if found.get("busy") == "port":
        return "running", "an opened port is in use"
    if found.get("busy") == "task":
        return "running", "waits for a scheduled task"
    if found.get("busy") == "" and "idle_since" in found:
        text = f"idle for {duration(now - found['idle_since'])}"
        if found.get("stops_at"):
            text += f", stops in {duration(found['stops_at'] - now)}"
        return "idle", text
    return "running", "running"


def overview(disk: bool = True) -> list[dict]:
    rows = []
    for name in settings.names():
        row = {"name": name, "kind": "stopped", "status": "stopped", "memory": None, "address": "",
               "disk": _disk(name) if disk else None}
        rows.append(row)
        try:
            info = podman.inspect(name)
            port = settings.load_working(name)["t3"]["port"]
        except KrabiceError as error:
            row["kind"], row["status"] = "problem", "problem: " + str(error).splitlines()[0]
            continue
        if info and info["State"]["Running"]:
            row["kind"], row["status"] = _status(name)
            row["memory"], row["process"] = _memory(info), info["State"]["Pid"]
            row["address"] = address(name, port)
    return rows


def _disk(name: str) -> int:
    # Nested containers have private files of other users. Not in `podman unshare`, because the projects are connected there.
    result = run("unshare", "--user", "--map-auto", "--map-root-user", "--mount", "du", "-skx", "--total", home(name), t3_data(name),
                 why=f"Measure the disk space of “{name}”")
    return int(result.stdout.splitlines()[-1].split()[0]) * 1024 if result.stdout else 0


def _memory(info: dict) -> int | None:
    folder = Path("/sys/fs/cgroup") / info["State"].get("CgroupPath", "").lstrip("/")
    try:
        used = int((folder / "memory.current").read_text())
        cache = re.search(r"^inactive_file (\d+)", (folder / "memory.stat").read_text(), re.M)
        return used - int(cache[1])
    except (OSError, TypeError):
        return None


# ---------------------------------------------------------------- creating

def free_port(start: int, taken: set[int]) -> int:
    for port in range(start, 65536):
        if port not in taken and port_is_free(port):
            return port
    raise KrabiceError("No free port was found.")


def port_is_free(port: int) -> bool:
    """Free at both addresses that a browser tries for localhost."""
    for kind, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(kind) as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind((address, port))
        except OSError as error:
            if kind == socket.AF_INET or error.errno == errno.EADDRINUSE:  # a computer without IPv6 is fine
                return False
    return True


def who_uses(port: int) -> str:
    found = podman.published_ports().get(port)
    return f"the container “{found}”" if found else "another program"


def port_becomes_free(port: int, seconds: float = 3) -> bool:
    """Podman's network helper can hold the port for a moment after its container has stopped."""
    end = time.monotonic() + seconds
    while not port_is_free(port):
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def ports_in_use(except_for: str = "") -> set[int]:
    """Computer ports that any krabice has in its settings."""
    taken = set()
    for name in settings.names():
        if name != except_for:
            try:
                values = settings.load_working(name)
            except KrabiceError:
                continue
            taken |= {values["t3"]["port"], *(entry["computer"] for entry in values["ports"])}
    return taken


def t3_ports() -> set[int]:
    """The computer ports of all T3 pages."""
    found = set()
    for name in settings.names():
        try:
            found.add(settings.load_working(name)["t3"]["port"])
        except KrabiceError:
            continue
    return found


def host_ports(except_for: str = "") -> dict[int, str]:
    """The computer's ports that a krabice may use, and which one. The page of T3 must not be at one of them."""
    found = {}
    for name in settings.names():
        if name != except_for:
            try:
                found.update(dict.fromkeys(settings.load_working(name)["network"]["host_ports"], name))
            except KrabiceError:
                continue
    return found


def create(name: str, folder: Path | None, network_options: dict, idle: str, git_name: str, git_email: str,
           agents: list[str] = (), chosen: list[str] = (), places: dict | None = None) -> None:
    check_new_name(name)
    with lock(".all"):
        if name in settings.names():
            raise KrabiceError(f"The krabice “{name}” exists already. Open it with: krabice {name} open")
        if data_folder(name).exists() or podman.inspect(name):
            raise KrabiceError(
                f"Data of an earlier krabice called “{name}” is still there: {short(data_folder(name))}. "
                "Choose another name, or move that folder away."
            )
        values = settings.defaults()
        values["idle"] = idle
        values["network"].update(network_options)
        values["git"] = {"name": git_name, "email": git_email}
        values["agents"] = list(agents)
        values["software"].update(bundles=list(chosen), folders=places or {})
        values["t3"].update(name=name, port=free_port(FIRST_PORT, ports_in_use() | set(host_ports()) | set(podman.published_ports())))
        values["ports"] = []
        values["folders"] = []
        if folder:
            values["folders"] = [{"path": short(folders.check_folder(folder)), "access": "write"}]
        text = settings.new_document(values)
        settings.check(settings.parse(text, name), name)
        for path, why in ((data_folder(name), f"Create the data folder of “{name}”"),
                          (home(name), "Create the home folder of the agents"),
                          (t3_data(name), "Create the data folder of T3")):
            show(why, f"> create {short(path)}")
            path.mkdir(parents=True, mode=0o700)
        write_file(settings_file(name), text, f"Save the settings of “{name}”")
        settings.remember(name)
    podman.base_image()


# ---------------------------------------------------------------- starting

def tools_hub(name: str) -> Path:
    """What the krabice sees as /opt/krabice. The krabice can't write to the hub itself."""
    return data_folder(name) / "tools"


def connections(values: settings.Settings) -> list[dict]:
    """Every folder this krabice may see: the owner's at their real paths, and those of krabice itself."""
    return [*({**folder, "target": folder["path"]} for folder in values.folders), *tools.connections(values)]


def outside(values: settings.Settings) -> list[dict]:
    """Folders outside the home. They are part of the container and can't change while it runs."""
    return [folder for folder in connections(values)
            if not any(Path(folder["target"]).is_relative_to(place) for place in (HOME, bundles.INSIDE))]


def internal_folders(name: str, values: settings.Settings, process: int | None = None) -> list[dict]:
    """What krabice mounts besides the owner's folders, for reading: each with its path on the computer, its target in the
    krabice and its access. With `process`, that of the running krabice, the Git folders and the files of the NVIDIA driver
    are those that are really mounted now. Those of a `bundle` come last, one bundle after the other."""
    found = [{"path": str(path), "target": str(target), "readonly": readonly} for path, target, readonly in (
        (home(name), HOME, False), (t3_data(name), t3_data(name), False), (tools_hub(name), bundles.INSIDE, True))]
    found += [*tools.shown_connections(values), *_driver_mounts(values, process)]
    found += [{"path": path, "target": path, "readonly": readonly} for path, readonly in _git_mounts(values, process).items()]
    own, order = {folder["path"] for folder in values.folders}, [None, *(bundle.key for bundle in tools.shown(values))]
    return sorted((folder for folder in found if folder["path"] not in own),
                  key=lambda folder: order.index(folder["bundle"].key if folder.get("bundle") else None))


def _driver_mounts(values: settings.Settings, process: int | None) -> list[dict]:
    """Each file of the NVIDIA driver, for the bundles that need them."""
    needed = [bundle for bundle in tools.shown(values) if bundle.mount_nvidia_driver]
    found = None
    if process:
        try:
            found = [{**file, "bundle": bundle} for bundle in needed for file in mounts.sources(str(bundle.inside), process)]
        except OSError:
            pass  # it has just stopped
    if found is None:
        found = [{"path": str(file), "target": str(bundle.inside / name), "readonly": True, "bundle": bundle}
                 for bundle in needed for name, file in nvidia.shown_files().items()]
    return sorted(found, key=lambda file: file["target"])


def _git_mounts(values: settings.Settings, process: int | None) -> dict[str, bool]:
    """The folders .git and .git/hooks that are mounted on themselves, and whether agents can only read them."""
    writable = [folder["path"] for folder in values.folders if not folder["readonly"]]
    if process:
        try:
            return {mount["path"]: mount["readonly"] for folder in writable for mount in mounts.mounted(folder, process)
                    if mount["path"].endswith(("/.git", "/.git/hooks"))}
        except OSError:
            pass  # it has just stopped
    return {str(path): path.name == "hooks" for folder in writable for project in _writable_projects(folder, values)
            if not (project / ".git/hooks").is_symlink() and (in_home(project) or not UNPROTECTED.search(str(project)))
            for path in (project / ".git", project / ".git/hooks")}


def _writable_projects(folder: str, values: settings.Settings) -> list[Path]:
    """The Git projects in a writable folder. Those in a read-only folder inside it need no mounts, which would be writable."""
    closed = [other["path"] for other in values.folders if other["readonly"] and Path(other["path"]).is_relative_to(folder)]
    return [project for project in folders.repositories(Path(folder)) if not any(project.is_relative_to(path) for path in closed)]


UNPROTECTED = re.compile(r'[,:"\n]')  # Podman can't mount a path outside the home that has one of these


def _find_outside_git(name: str, values: settings.Settings) -> None:
    """Look once per start for writable Git projects outside the home. Their mounts are part of the container too, and
    everything else only reads this note."""
    there, found = {Path(folder["path"]): folder["readonly"] for folder in outside(values)}, {}
    writable = [Path(folder["path"]) for folder in values.folders if not there.get(Path(folder["path"]), True)]
    for project in sorted({project for folder in writable for project in folders.repositories(folder)}):
        nearest = max((place for place in there if project.is_relative_to(place)), key=lambda place: len(place.parts))
        if there[nearest]:
            continue  # the owner made this part read-only
        if UNPROTECTED.search(str(project)):
            values.warnings.append(f"Agents can leave Git hooks in {short(project)}, because Podman can't protect a path with a comma, "
                                   "a colon or a quotation mark. Rename the folder to change that.")
            continue
        try:
            found.update((place["path"], place) for place in folders.protect_hooks(project))
        except OSError as error:
            values.warnings.append(f"The Git hooks in {short(project)} aren't protected, because .git/hooks can't be created: {error.strerror}.")
    note(name, outside_git=[place for path, place in found.items() if Path(path) not in there] or None)  # the owner's own choice comes first


def own_folders(name: str) -> list[str]:
    return [str(t3_data(name))] if t3_data(name).is_relative_to(HOME) else []


# All rights of Linux except SETUID and SETGID. They are dropped by name, because `--cap-add` would give
# the two to the agent itself. This way only programs that bring them can use them.
OTHER_RIGHTS = """AUDIT_CONTROL AUDIT_READ AUDIT_WRITE BLOCK_SUSPEND BPF CHECKPOINT_RESTORE CHOWN DAC_OVERRIDE DAC_READ_SEARCH
FOWNER FSETID IPC_LOCK IPC_OWNER KILL LEASE LINUX_IMMUTABLE MAC_ADMIN MAC_OVERRIDE MKNOD NET_ADMIN NET_BIND_SERVICE
NET_BROADCAST NET_RAW PERFMON SETFCAP SETPCAP SYSLOG SYS_ADMIN SYS_BOOT SYS_CHROOT SYS_MODULE SYS_NICE SYS_PACCT SYS_PTRACE
SYS_RAWIO SYS_RESOURCE SYS_TIME SYS_TTY_CONFIG WAKE_ALARM""".split()
SYSTEM_CALLS = DATA / "system-calls.json"
PODMANS_SYSTEM_CALLS = [Path("/etc/containers/seccomp.json"), Path("/usr/share/containers/seccomp.json")]


def allow_system_calls(profile: dict, names: list[str]) -> dict:
    """Podman's list of allowed system calls, with these allowed too."""
    rules = [{**rule, "names": left} for rule in profile["syscalls"] if (left := [name for name in rule["names"] if name not in names])]
    return {**profile, "syscalls": [*rules, {"names": names, "action": "SCMP_ACT_ALLOW"}]}


def _write_system_calls() -> None:
    usual = next((path for path in PODMANS_SYSTEM_CALLS if path.is_file()), None)
    if not usual:
        raise KrabiceError(f"Podman's list of allowed system calls is missing: {PODMANS_SYSTEM_CALLS[-1]}. "
                           "Install it with: sudo apt install golang-github-containers-common")
    text = json.dumps(allow_system_calls(json.loads(usual.read_text()), ["chroot", "sethostname"]))
    write_file(SYSTEM_CALLS, text, f"Save the allowed system calls: {usual}, plus chroot and sethostname")


def container_options(name: str, values: settings.Settings) -> list[str]:
    """Everything Podman can't change later. A difference here means a new container.
    Without a bundle that needs `rules`, these are the strictest options."""
    rules = tools.container_rules(values)
    rights = ["--cap-drop=ALL", "--security-opt=no-new-privileges"]
    if "allow_setuid_programs" in rules:
        rights = [f"--cap-drop={','.join(OTHER_RIGHTS)}"]
    options = [
        "--hostname", name, "--label", f"krabice.name={name}",
        "--userns=keep-id", *rights, "--init",
        "--passwd-entry", f"$USERNAME:*:$UID:$GID::{HOME}:/bin/bash",
        # Podman passes proxy variables on, and T3 prints a sign-in link that logs would keep.
        "--http-proxy=false", "--log-driver=none",
        "--network=pasta", "--dns=127.0.0.1", "--publish", f"127.0.0.1:{values['t3']['port']}:{network.T3_PORT}",
        "--tmpfs", "/run/krabice:rw,mode=0755,size=4m",
        "--env", f"HOME={HOME}", "--env", f"T3CODE_HOME={t3_data(name)}",
        "--mount", f"type=bind,source={home(name)},destination={HOME},bind-propagation=rslave",
        "--mount", f"type=bind,source={t3_data(name)},destination={t3_data(name)}",
        "--mount", f"type=bind,source={tools_hub(name)},destination={bundles.INSIDE},bind-propagation=rslave,ro=true",
        "--workdir", str(HOME),
    ]
    if "allow_chroot_and_sethostname" in rules:
        options.append(f"--security-opt=seccomp={SYSTEM_CALLS}")
    if "unmask_proc_and_sys" in rules:
        options.append("--security-opt=unmask=ALL")
    elif "allow_systemd" in rules:
        options.append("--security-opt=unmask=/sys/fs/cgroup")
    if "allow_systemd" in rules:  # programs find it with these, and Podman too. See `_start_systemd`
        session = f"/run/user/{os.getuid()}"
        options += ["--env", f"XDG_RUNTIME_DIR={session}", "--env", f"DBUS_SESSION_BUS_ADDRESS=unix:path={session}/bus"]
    if "add_tun_device" in rules:
        options.append("--device=/dev/net/tun")
    if "add_nvidia_devices" in rules:
        options += [f"--device={device}" for device in nvidia.devices()]
    if rules - {"add_nvidia_devices"}:  # empty after every start, and the only place where AppArmor lets Podman's network program work
        options += ["--tmpfs", "/run/user:rw,mode=1777,size=64m"]
    for folder in [*outside(values), *state(name).get("outside_git", [])]:
        rights = ",ro=true" if folder["readonly"] else ""
        options += ["--mount", f"type=bind,source={folder['path']},destination={folder['path']}{rights}"]
    return options


def fingerprint(options: list[str]) -> str:
    return hashlib.sha256("\0".join(options).encode()).hexdigest()[:16]


def _fits(name: str, values: settings.Settings, info: dict) -> bool:
    """Whether the present container can be used on, maybe with something more installed in it."""
    labels, wanted, have = info["Config"]["Labels"], tools.wanted(values), state(name).get("installed", {})
    return (labels.get("krabice.recipe") == podman.recipe() and labels.get("krabice.options") == fingerprint(container_options(name, values))
            and have.get("id") == info["Id"] and all(set(have[kind]) <= set(wanted[kind]) for kind in wanted))


def needs_new_container(name: str) -> bool:
    """Whether the next start replaces the container. What was changed in it by hand is lost then."""
    info = podman.inspect(name)
    return bool(info) and not _fits(name, settings.load_working(name), info)


def ensure_container(name: str, values: settings.Settings, image: str = "") -> dict:
    """Create the container, or replace a stopped one if something changed or was removed.

    Returns what still has to be installed. The old container is kept as `<name>.old` until T3 has started in
    the new one, see `_or_go_back` and `_keep_new_container`. With `image` there is always a new one, from that base.
    """
    options = container_options(name, values)
    for option in (str(HOME), *(folder["path"] for folder in outside(values))):
        if "," in option or ":" in option:
            raise KrabiceError(f"Podman can't use “{option}”, because its name contains a comma or a colon. Rename it.")
    info = _finish_interrupted(name, values, image)
    wanted, have = tools.wanted(values), state(name).get("installed", {})
    if info and not image and _fits(name, values, info):
        return {kind: [item for item in wanted[kind] if item not in have[kind]] for kind in wanted}

    new_recipe = bool(info) and info["Config"]["Labels"].get("krabice.recipe") != podman.recipe()
    present = info["ImageName"] if info and not new_recipe else ""
    # Another base may have a newer T3, so only an update or a new recipe changes it.
    base = image or (present if present and podman.has_base(present) else podman.base_image())
    fresh, backup = f"{name}.new", ""
    if leftover(name, "new", f"Check for a half-made container of “{name}”"):
        run("podman", "rm", "--force", "--time", "0", container(fresh), why=f"Remove the half-made container of “{name}”", check="A half-made container couldn't be removed.")
    if "allow_chroot_and_sethostname" in tools.container_rules(values):
        _write_system_calls()
    run("podman", "create", "--name", container(fresh), "--label", f"krabice.options={fingerprint(options)}", *options, base,
        why=f"Create the container of “{name}”", check="The container couldn't be created.")
    try:
        if any(wanted.values()):
            mount(name, [])
            run("podman", "start", container(fresh), why="Start the new container to install software",
                check="The container couldn't be started.")
            _open_debian(fresh, values, wanted)
            tools.install(fresh, wanted, values)
            run("podman", "stop", "--time", "2", container(fresh), why="Stop the new container", check="The container couldn't be stopped.")
        if info and (image or info["ImageName"] != base):
            backup = tools.back_up_t3(name, t3_data(name)).name
    except BaseException as error:
        run("podman", "rm", "--force", "--time", "0", container(fresh), why=f"Remove the half-made container of “{name}”")
        if isinstance(error, KrabiceError) and info:
            raise KrabiceError(str(error) + _way_back(new_recipe, image)) from None
        raise
    if info:
        _remove_old_container(name)  # its name is needed now
        note(name, replaced={"state": state(name), "backup": backup, "new_recipe": new_recipe})
        run("podman", "rename", container(name), container(f"{name}.old"), why="Set the old container aside",
            check="The old container couldn't be renamed.")
    run("podman", "rename", container(fresh), container(name), why="Give the new container its final name",
        check="The new container couldn't be renamed.")
    note(name, installed={"id": podman.inspect(name)["Id"], **wanted})
    return {kind: [] for kind in wanted}


def _way_back(new_recipe: bool, image: str) -> str:
    """What the owner can do after a container couldn't be replaced. An update says it itself."""
    if new_recipe:
        return ("\n  The old container and all conversations are kept, but this version of krabice can't use that container. "
                "Try again, or install the previous version of krabice, which makes it work again.")
    return "" if image else "\n  The old container is kept. Undo the last change to use it again."


def _finish_interrupted(name: str, values: settings.Settings, image: str) -> dict | None:
    """Tidy up when a command ended before T3 had started in a new container. Returns the container to go on with:
    the new one gets another try if it still fits. Otherwise it is the old one."""
    info, replaced = podman.inspect(name), state(name).get("replaced")
    if info and not replaced:
        return info
    if not leftover(name, "old", f"Check for an old container of “{name}”"):
        note(name, replaced=None)  # it ended before anything was replaced
        return info
    if info and not image and _fits(name, values, info):
        return info
    _go_back(name)
    return podman.inspect(name)


def _go_back(name: str) -> None:
    """Bring back the old container, with its T3 data and its notes. After a crash this can be done again from the start."""
    run("podman", "rm", "--force", "--time", "0", container(name), why=f"Remove the new container of “{name}”, in which T3 didn't start",
        check="The new container couldn't be removed.")
    if replaced := state(name).get("replaced"):
        if replaced["backup"]:
            tools.restore_t3(tools.BACKUPS / name / replaced["backup"], t3_data(name))
        write_file(data_folder(name) / "state.json", json.dumps(replaced["state"]), f"Restore the notes about the old container of “{name}”")
    run("podman", "rename", container(f"{name}.old"), container(name), why="Go back to the old container",
        check="The old container couldn't be renamed back.")


@contextmanager
def _or_go_back(name: str, image: str):
    """When a start fails, stop the krabice. If its container is new, bring back the old one."""
    try:
        yield
    except BaseException as error:
        _stop(name)
        replaced = state(name).get("replaced")
        if not replaced or not leftover(name, "old", f"Check for an old container of “{name}”"):
            raise
        _go_back(name)
        if isinstance(error, KrabiceError):
            raise KrabiceError(str(error) + _way_back(replaced["new_recipe"], image)) from None
        raise


def _keep_new_container(name: str, image: str) -> None:
    """T3 has started. Forget the way back first, so that no crash can bring back old conversations later."""
    replaced = state(name).get("replaced")
    if replaced and replaced["backup"]:
        check_t3_data(name)
    note(name, replaced=None)
    _remove_old_container(name)
    if replaced and replaced["new_recipe"] and not image:
        podman.remove_old_bases()


def _remove_old_container(name: str) -> None:
    if leftover(name, "old", f"Check for an old container of “{name}”"):
        run("podman", "rm", "--force", "--time", "0", container(f"{name}.old"), why=f"Remove the old container of “{name}”")


def check_folders(values: settings.Settings) -> dict[str, str]:
    """Problems by folder. Settings can be edited by hand, and a folder can be replaced by a link."""
    problems = {}
    for folder in values.folders:
        path = Path(folder["path"])
        try:
            real = folders.check_folder(path)
            if real != path:
                problems[folder["path"]] = f"{short(path)} is a link to {short(real)}. Add the real folder instead."
        except KrabiceError as error:
            problems[folder["path"]] = str(error)
    return problems


def mount(name: str, wanted: list[dict], keep: list[str] = ()) -> list[str]:
    """Make these the only folders and files connected to the krabice. What is connected at the places in `keep` stays too."""
    tools.make(tools_hub(name), f"Create the folder for tools and skills of “{name}”")
    hubs = [(home(name), HOME, own_folders(name)), (tools_hub(name), bundles.INSIDE, [])]
    what = "folders and files of the NVIDIA driver" if any(folder.get("file") for folder in wanted) else "folders"
    why = f"Connect {what} to “{name}”" if wanted else f"Disconnect all folders from “{name}”"
    return podman.in_podman(HERE / "mounts.py", why=why, request={"hubs": [
        {"hub": str(hub), "seen_as": str(place), "own": own,
         "folders": [folder for folder in wanted if Path(folder["target"]).is_relative_to(place)],
         "keep": [target for target in keep if Path(target).is_relative_to(place)]}
        for hub, place, own in hubs]})


def connect_folders(name: str, values: settings.Settings, driver: list[dict] | None = None) -> list[str]:
    """Connect the folders in the home, disconnect all others. Folders with a problem are left out.
    `driver` has the files of the NVIDIA driver, if they are known already."""
    bad, keep = check_folders(values), []
    if driver is None:
        try:
            driver = tools.nvidia_driver(values)
        except KrabiceError as error:  # such as an update of the driver. Until the computer restarts, only the files from before fit
            driver, keep = [], _connected_driver(name, values)
            if not keep:
                bad[""] = str(error)
    if driver:  # noted before they are created, so that they are found again after a crash
        note(name, driver_places=sorted({*state(name).get("driver_places", []), *_driver_places(driver)}))
    wanted, chosen = [*driver], {folder["path"] for folder in values.folders} - {folder["path"] for folder in outside(values)}
    for folder in connections(values):
        if folder["path"] not in bad:
            wanted.append(folder)
            if folder["path"] in chosen and not folder["readonly"]:
                wanted += [{**place, "target": place["path"]} for project in _writable_projects(folder["path"], values)
                           for place in folders.protect_hooks(project)]
    unique = {folder["target"]: folder for folder in reversed(wanted)}  # what the owner chose comes first
    return [*bad.values(), *mount(name, list(unique.values()), keep)]


def check_start(name: str, values: settings.Settings) -> list[dict]:
    """Everything about a start that can be known before, also while the krabice still runs. Returns the files of the
    NVIDIA driver, if a bundle needs them."""
    if problems := check_folders(values):
        raise _folder_problem(name, problems.values())
    if new_rules(name, values):
        raise KrabiceError(f"An agent or a bundle of “{name}” loosens its restrictions, and you haven't agreed to that yet. Agree with: krabice {name} restart")
    driver = _prepare_nvidia(name, values)
    for bundle in tools.chosen(values):
        tools.fill(bundle)
    connections(values)  # a bundle's own folder can be missing
    if other := host_ports(except_for=name).get(values["t3"]["port"]):
        raise KrabiceError(
            f"Port {values['t3']['port']} is a host port of “{other}”, which could open the page of T3 there. "
            f"Remove it with: krabice {other} host-port remove {values['t3']['port']}\n"
            f"  Or change “port” under [t3] with: krabice {name} edit"
        )
    podman.base_image()  # a new version of krabice needs a new one, and building it can fail
    return driver


def prepare(name: str, values: settings.Settings, image: str = "") -> int:
    """Start the container with its protections and tools, but don't let T3 start yet. With `image` it is a new one."""
    driver = check_start(name, values)
    if not port_becomes_free(values["t3"]["port"]):
        raise KrabiceError(
            f"Port {values['t3']['port']} is used by {who_uses(values['t3']['port'])}. Stop that, "
            f"or change “port” under [t3] with: krabice {name} edit"
        )
    _tidy_driver(name, driver, still_mounted=mount(name, []))
    _find_outside_git(name, values)
    with _or_go_back(name, image):
        missing = ensure_container(name, values, image)
        _set_memory(name, values)
        run("podman", "start", container(name), why=f"Start “{name}”", check="The container couldn't be started.")
        if any(missing.values()):  # before the krabice can see folders and logins
            _open_debian(name, values, missing)
            try:
                tools.install(name, missing, values)
                _installed(name, missing)
            except KrabiceError as error:  # the krabice is still useful without it
                values.warnings.append(str(error))
        if not any(missing.values()) or not values["network"]["internet"]:
            tools.set_network(name, values["network"])
        if problems := connect_folders(name, values, driver):
            raise _folder_problem(name, problems)
    return podman.inspect(name)["State"]["Pid"]


def _prepare_nvidia(name: str, values: settings.Settings) -> list[dict]:
    """Before anything else, because Podman refuses to start a container whose devices are missing. Returns the driver's files."""
    needed = [bundle for bundle in tools.chosen(values) if bundle.mount_nvidia_driver or "add_nvidia_devices" in bundle.rules]
    try:
        if "add_nvidia_devices" in tools.container_rules(values):
            nvidia.prepare_devices()
        return tools.nvidia_driver(values)
    except KrabiceError as error:
        kind = "agent" if needed[0].agent else "bundle"
        raise KrabiceError(f"{error}\n  To use “{name}” without the graphics card: krabice {name} {kind} remove {needed[0].key}") from None


def _driver_places(driver: list[dict]) -> set[str]:
    """Where the driver's files appear below the hub, such as nvidia/libcuda.so.1."""
    return {str(Path(file["target"]).relative_to(bundles.INSIDE)) for file in driver}


def _connected_driver(name: str, values: settings.Settings) -> list[str]:
    """Where the krabice has files of the driver since its start, for the bundles that still need them."""
    needed = [bundle.key for bundle in tools.chosen(values) if bundle.mount_nvidia_driver]
    return [str(bundles.INSIDE / place) for place in state(name).get("driver_places", []) if place.partition("/")[0] in needed]


def _tidy_driver(name: str, driver: list[dict], still_mounted: list[str]) -> None:
    """Each of the driver's files is mounted on an empty one. Delete those that aren't needed any more, because the driver
    has another version or its bundle is gone. Only those that krabice noted, and only while nothing is mounted there."""
    hub, needed, known = tools_hub(name), _driver_places(driver), set(state(name).get("driver_places", []))
    left = known - needed
    if left and not still_mounted and not mounts.mounted(str(hub)):
        for place in sorted(left):
            _delete_empty_file(hub, place)
        left = set()
    note(name, driver_places=sorted(needed | left) or None)


def _delete_empty_file(hub: Path, place: str) -> None:
    """Never through a link, and never a file that has something in it."""
    folder, _, file = place.partition("/")
    if folder in ("", ".", "..") or file in ("", ".", "..") or "/" in file:
        return
    try:
        opened = os.open(hub / folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return  # the folder is gone, or it is a link
    try:
        status = os.stat(file, dir_fd=opened, follow_symlinks=False)
        if stat.S_ISREG(status.st_mode) and not status.st_size:
            show("Delete an unused placeholder for a file of the NVIDIA driver", f"> delete {short(hub / place)}")
            os.unlink(file, dir_fd=opened)
    except FileNotFoundError:
        pass
    finally:
        os.close(opened)


def _open_debian(name: str, values: settings.Settings, what: dict) -> None:
    """Network rules for an installation. With the whole internet allowed, they are the usual ones."""
    if values["network"]["internet"]:
        tools.set_network(name, values["network"])
    else:
        tools.set_network(name, values["network"], tools.install_sites(**what),
                          f"Allow the package servers for “{name}”")


def _folder_problem(name: str, problems) -> KrabiceError:
    return KrabiceError(
        "The krabice didn't start, because a folder can't be connected:\n  " + "\n  ".join(problems)
        + f"\n  Fix it, or remove the folder with: krabice {name} folder remove <folder>"
    )


def _installed(name: str, more: dict) -> None:
    have = state(name)["installed"]
    note(name, installed={**have, **{kind: sorted({*have[kind], *more[kind]}) for kind in more}})


def agent(name: str, values: settings.Settings) -> tuple[str, str]:
    """The agent's name and email in Git."""
    return values["git"]["name"] or f"{name} agent", values["git"]["email"] or f"agent@{name}.invalid"


def environment(name: str, values: settings.Settings) -> str:
    """Variables for T3 and its agents. They travel through a pipe, so no process list shows them."""
    variables, _ = tools.variables(name, values)
    for role in ("AUTHOR", "COMMITTER"):
        variables[f"GIT_{role}_NAME"], variables[f"GIT_{role}_EMAIL"] = agent(name, values)
    return "".join(f"export {key}={shlex.quote(value)}\n" for key, value in variables.items())


def _known_zone(zone: str) -> str:
    """The present name of a time zone, or nothing if this computer doesn't know it. Old names, such as
    US/Pacific, are links here, and the krabice may not have them."""
    zone = re.sub(r"^(posix|right)/", "", zone)
    try:
        zoneinfo.ZoneInfo(zone)
    except (ValueError, OSError, zoneinfo.ZoneInfoNotFoundError):
        return ""
    file = next((file for folder in zoneinfo.TZPATH if (file := Path(folder, zone)).is_file()), None)
    present = os.path.realpath(file).partition("/zoneinfo/")[2] if file else ""
    return re.sub(r"^(posix|right)/", "", present) or zone


def time_zone() -> str:
    """This computer's time zone, such as Europe/Prague, or nothing if it isn't clear."""
    def linked(path) -> str:
        return os.path.realpath(path).partition("/zoneinfo/")[2]

    asked = os.environ.get("TZ", "").removeprefix(":")
    if zone := _known_zone(linked(asked) if asked.startswith("/") else asked):
        return zone
    if not LOCAL_TIME.exists():
        return "Etc/UTC"  # that is what a missing file means
    if zone := _known_zone(linked(LOCAL_TIME)):
        return zone
    try:
        return _known_zone(ZONE_NAME.read_text().strip())  # only now, because it can be out of date
    except (OSError, ValueError):
        return ""


def _zone_variable(name: str, zone: str) -> tuple[str, list[str]]:
    """The line that gives T3 and its agents this time zone, and warnings. Programs take an unknown one for UTC without a word."""
    if not zone:
        return "", [f"This computer's time zone isn't clear, so “{name}” uses UTC. Set it with: timedatectl set-timezone <zone>"]
    if execute(name, "test", "-f", f"/usr/share/zoneinfo/{zone}", why=f"Check if “{name}” knows the time zone {zone}").returncode:
        return "", [f"“{name}” doesn't know the time zone {zone}, so it uses UTC. Newer time zones come with: krabice update"]
    return f"export TZ={shlex.quote(zone)}\n", []


def _zone_changed(name: str) -> list[str]:
    """Say once that the computer has another time zone than the running krabice, for example after a flight."""
    zone = time_zone()
    with lock(name, wait=False) as locked:
        running = running_note(name)
        if not locked or not running.get("applied") or zone in ("", running.get("zone"), running.get("zone_told")):
            return []
        _remember_running(name, zone_told=zone)
    return [f"This computer's time zone is {zone} now. It applies after: krabice {name} restart"]


LOCAL_TIME, ZONE_NAME = Path("/etc/localtime"), Path("/etc/timezone")
STOP_BUTTON = {"id": "krabice-stop", "name": "Stop krabice", "command": "krabice-stop", "icon": "configure", "runOnWorktreeCreate": False}


def _first_t3_settings(name: str) -> None:
    """Once per krabice, while T3 is off: the button that stops the krabice, no request for a GitHub star,
    and in a new krabice new worktrees from the local branch."""
    if state(name).get("t3_settings"):
        return
    new = not state(name).get("t3_name")
    # Fetching from the remote often fails in a krabice, and it misses commits that aren't pushed.
    wanted = {"newWorktreesStartFromOrigin": False} if new else {}
    # T3 remembers this per krabice, so it would ask again in each one. The README passes the request on.
    prepared = {**wanted, "githubStarPromptDismissed": True, "defaultProjectScripts": [STOP_BUTTON]}
    execute(name, "krabice-t3-settings", stdin=json.dumps(prepared),
            why="Set T3's first settings (input: button “Stop krabice”, no request for a GitHub star"
                + (", new worktrees from the local branch" if new else "") + ")",
            check="T3's settings couldn't be prepared.")
    note(name, t3_settings=True)


def prepare_t3(name: str, values: settings.Settings) -> list[str]:
    """Give T3 its name, theme and projects. Works while T3 runs and before it starts."""
    done, problems = state(name), []
    execute(name, "krabice-home", stdin=json.dumps(tools.home_files(values)),
            why="Set up the agents' home folder (input: links to your skills and krabice's instructions)",
            check="The agents' instructions couldn't be put into the krabice.")
    wanted = {"t3_name": values["t3"]["name"], "t3_theme": values["t3"]["theme"]}
    if done.get("t3_name") != wanted["t3_name"]:
        if execute(name, "t3", "environment", "name", "--", wanted["t3_name"], why="Set T3's name").returncode:
            problems.append("T3 didn't accept the krabice's name.")
        else:
            note(name, t3_name=wanted["t3_name"])
    if done.get("t3_theme", "") != wanted["t3_theme"]:
        command = ["set", "--", wanted["t3_theme"]] if wanted["t3_theme"] else ["clear"]
        if execute(name, "t3", "theme", *command, why="Set T3's theme").returncode:
            problems.append(f"T3 doesn't know the theme “{wanted['t3_theme']}”.")
        else:
            note(name, t3_theme=wanted["t3_theme"])
    projects = done.get("projects", [])
    for folder in values.folders:
        if not folder["readonly"] and folder["path"] not in projects:
            result = execute(name, "t3", "project", "add", "--", folder["path"], why="Add the folder to T3 as a project")
            if result.returncode and "AlreadyExists" not in result.stdout + result.stderr:
                problems.append(f"T3 couldn't add the project {short(folder['path'])}. Add it in T3 yourself.")
            else:
                projects = [*projects, folder["path"]]
                note(name, projects=projects)
    return problems


def open_krabice(name: str, sign_in: bool = False, link: bool = True) -> tuple[str, list[str]]:
    """Start the krabice if needed. Returns the address to show in the browser, and warnings."""
    must_exist(name)
    with lock(name):
        values = settings.load_working(name)
        warnings = values.warnings
        info = podman.inspect(name)
        if not is_open(name, info):
            if info and info["State"]["Running"]:
                _stop(name)
            elif reason := why_stopped(name):
                warnings.append(reason)
            start(name, values)
            warnings += _newly_closed(name, values)
        else:
            try:
                warnings += _sync(name, values, info)
            except KrabiceError as error:  # such as a missing bundle. The krabice still runs as before
                warnings.append(settings.still_working(name, error))
        place = address(name, values["t3"]["port"])
        if link and (sign_in or not signed_in(name)):
            place += _pairing(name)
        return place, warnings


def why_stopped(name: str) -> str:
    """Why the krabice stopped without the owner using `krabice`, if it did."""
    found = idle_note(name)
    if "stopped" not in found:
        return ""
    when = time.strftime("%d %B at %H:%M", time.localtime(found["stopped"])).lstrip("0")
    if found["why"] == "button":
        return f"The krabice was stopped with the button in T3 on {when}."
    return f"The krabice stopped by itself on {when}, because nobody used it. Change that with: krabice {name} idle <time>"


def start(name: str, values: settings.Settings, image: str = "") -> None:
    """Start a stopped krabice completely, with `image` in a new container from that base. Adds warnings to the settings."""
    _forget_running(name)  # it may have stopped by itself
    process = prepare(name, values, image)
    with _or_go_back(name, image):
        values.warnings += _back_up(name, values) if values["backup"] else []
        values.warnings += tools.variables(name, values)[1]
        _first_t3_settings(name)
        # Only here, because a running krabice can use most new bundles only after a restart.
        execute(name, "sh", "-c", "cat > /etc/krabice/about.md", stdin=tools.about(values), root=True,
                why="Save krabice's instructions for the agents (input: instructions, also from bundles)",
                check="The agents' instructions couldn't be written.")
        values.warnings += prepare_t3(name, values)
        _set_idle(name, values)
        zone = time_zone()
        variable, unclear = _zone_variable(name, zone)
        values.warnings += unclear
        execute(name, "ln", "-sfn", f"/usr/share/zoneinfo/{zone if variable else 'Etc/UTC'}", "/etc/localtime", root=True,
                why=f"Set the time zone of “{name}”")
        if "allow_systemd" in tools.container_rules(values):
            _start_systemd(name)
        execute(name, "krabice-start", stdin=environment(name, values) + variable, root=True, check="T3 couldn't be started.",
                why="Let T3 start (input: Git name, sign-ins, time zone and other variables)")
        _wait_for_t3(name, values["t3"]["port"], process)
        _keep_new_container(name, image)
        if _port_services(name, values, process):
            values.warnings += _sync_ports(name, values, process)
    _remember_running(name, applied=_applied(values, process), rules=_rules(values, process), started=needs_restart(name, values),
                      zone=zone, folders=_access(values), first_folders=_access(values))


def _start_systemd(name: str) -> None:
    """Only once everything is protected, because it also starts services that the agent has set up before."""
    script = (HERE / "systemd.sh").read_text()
    execute(name, "sh", "-s", "groups", stdin=script, network=True, check="The control groups couldn't be prepared.",
            why="Let agents divide memory and processor time among their programs (input: krabice's script systemd.sh)")
    execute(name, "sh", "-s", "start", stdin=script, check="systemd couldn't be started.",
            why="Start systemd for the agents' services (input: krabice's script systemd.sh)")


def _back_up(name: str, values: settings.Settings) -> list[str]:
    backups, problems = tools.back_up(name, values, state(name).get("backups", {}))
    note(name, backups=backups)
    return problems


def back_up(name: str) -> list[str]:
    """Save the commits right now. A stopped krabice does it at its next start."""
    with lock(name):
        return _back_up(name, settings.load(name)) if is_open(name, podman.inspect(name)) else []


def _set_idle(name: str, values: settings.Settings) -> None:
    rules = {"seconds": settings.idle_seconds(values["idle"]), "ports": [entry["krabice"] for entry in values["ports"]]}
    execute(name, "sh", "-c", "cat > /run/krabice/idle.new && mv /run/krabice/idle.new /run/krabice/idle", stdin=json.dumps(rules),
            root=True,
            why=f"Set when “{name}” stops by itself (input: idle time and open ports)", check="The idle time couldn't be set.")


def _set_memory(name: str, values: settings.Settings) -> None:
    """Without extra swap space, because a computer that swaps gets very slow."""
    limit = settings.memory_bytes(values["memory"])
    run("podman", "update", "--memory", limit, "--memory-swap", limit, container(name),
        why=f"Set the memory limit of “{name}”: {settings.memory_text(values['memory'])}", check="The memory limit couldn't be set.")


def _wait_for_t3(name: str, port: int, process: int) -> None:
    for _ in range(240):
        try:
            # Not urllib: it would ask the owner's proxy, which can't know this computer's own ports.
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            connection.request("GET", "/")
            if connection.getresponse().status == 200:
                return
        except (http.client.HTTPException, OSError):
            pass
        finally:
            connection.close()
        time.sleep(0.25)
        if not Path(f"/proc/{process}").exists():
            break
    raise KrabiceError(f"T3 didn't start.{_last_errors(name)}\n  Try again, and look inside the krabice with: krabice {name} shell")


def _last_errors(name: str) -> str:
    """What T3 said last, also when the krabice has ended already. The agent can write there too."""
    log = data_folder(name) / "t3-errors.log"
    if run("podman", "cp", f"{container(name)}:/tmp/t3-errors.log", log, why="Save T3's error messages").returncode:
        return ""
    try:
        # Never wait: the agent can put a named pipe there, and reading that wouldn't end.
        with open(os.open(log, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                return ""
            file.seek(max(0, os.fstat(file.fileno()).st_size - 20_000))  # only the end, because it can be very large
            lines = [progress.clean(line)[:300] for line in file.read(20_000).decode(errors="replace").splitlines()]
    except OSError:
        return ""
    if not (told := [line for line in lines if line.strip() and "token" not in line.lower()][-4:]):
        return ""
    return " Its last messages:\n    " + "\n    ".join(told) + f"\n  All of them: {short(log)}"


def signed_in(name: str) -> bool:
    """Whether any browser is signed in to T3. Only T3 knows, because a sign-in link may never be used."""
    result = execute(name, "t3", "auth", "session", "list", "--json", why="Check if a browser is signed in to T3")
    try:
        return bool(json.loads(result.stdout))
    except ValueError:
        return False  # a new link does no harm


def _pairing(name: str) -> str:
    """The last part of a one-time sign-in link. Never print the command's output on errors."""
    result = execute(name, "t3", "pair", why="Create a one-time sign-in link for T3")
    found = re.search(r"/pair#token=[\w-]+", result.stdout)
    if not found:
        raise KrabiceError(f"T3 is running, but gave no sign-in link. Try again with: krabice {name} open --sign-in")
    return found[0]


# ---------------------------------------------------------------- changing a running krabice

def needs_restart(name: str, values: settings.Settings) -> str:
    """Changes when something changed that a running krabice can't take over."""
    return fingerprint([*container_options(name, values), environment(name, values)])


def running_note(name: str) -> dict:
    """What is only true while it runs: the settings it has taken over, and those it started with."""
    try:
        return json.loads((RUNTIME / f"{name}.json").read_text())
    except (OSError, ValueError):
        return {}


def _remember_running(name: str, **changes) -> None:
    write_file(RUNTIME / f"{name}.json", json.dumps({**running_note(name), **changes}),
               f"Save the settings that “{name}” runs with")


def _applied(values: settings.Settings, process: int) -> str:
    return hashlib.sha256(json.dumps([_rules(values, process), values.values]).encode()).hexdigest()


def _rules(values: settings.Settings, process: int) -> str:
    """Also different if a new version of krabice makes other rules, so they apply to what runs already."""
    rules = values["network"]
    return hashlib.sha256(json.dumps([process, network.firewall(rules, []), network.resolver(rules)]).encode()).hexdigest()


def _newly_closed(name: str, values: settings.Settings) -> list[str]:
    """Say once that something the krabice uses can't reach its sites, because the internet is off. The owner may not know:
    a new version of a bundle can need another site, and older versions of krabice left them all open."""
    closed, known = tools.closed_sites(values), set(state(name).get("closed_sites", []))
    note(name, closed_sites=sorted({site for sites in closed.values() for site in sites}) or None)
    if not (new := {key: sites for key, sites in closed.items() if set(sites) - known}):
        return []
    sites = dict.fromkeys(site for found in new.values() for site in found if site not in known)
    return [f"The internet is off for “{name}”, so {listed([bundles.load(key).short_name for key in new])} can't reach {listed(list(sites))}. "
            f"Allow that with: krabice {name} net allowed add {' '.join(new)}"]


def newly_closed(name: str) -> list[str]:
    """What the owner hasn't heard about yet, see above. From now on it is known."""
    with lock(name):
        return _newly_closed(name, settings.load_working(name))


class AfterRestart(str):
    """A note about something that ends or applies with the next restart."""


def _access(values: settings.Settings) -> dict[str, bool]:
    """The owner's folders, and whether agents can only read them."""
    return {folder["path"]: folder["readonly"] for folder in values.folders}


def in_home(path: str | Path) -> bool:
    """Others are a fixed part of the container, see `outside`."""
    return Path(path).is_relative_to(HOME)


def less_access(before: dict[str, bool], now: dict[str, bool]) -> list[str]:
    """Folders that agents could change or read before, and can't any more. The folders around them count too."""
    def allowed(path: str, places: dict[str, bool]) -> int:
        around = [place for place in places if Path(path).is_relative_to(place)]
        return 0 if not around else 1 if places[max(around, key=len)] else 2

    return sorted(path for path in {*before, *now} if allowed(path, now) < allowed(path, before))


def _sync(name: str, values: settings.Settings, info: dict, ports_too: bool = False) -> list[str]:
    process = info["State"]["Pid"]
    if running_note(name).get("applied") == _applied(values, process):
        return _sync_ports(name, values, process) if ports_too else []
    _remember_running(name, applied="again")  # until all below worked, also if the settings change back meanwhile
    # Network first: a stricter rule shouldn't wait for anything else.
    if running_note(name).get("rules") != _rules(values, process):
        tools.set_network(name, values["network"])
        _remember_running(name, rules=_rules(values, process))
    problems = connect_folders(name, values)
    _set_idle(name, values)
    limit_later = (_memory(info) or 0) > settings.memory_bytes(values["memory"])  # setting it now would end programs
    if not limit_later:
        _set_memory(name, values)
    problems += _sync_ports(name, values, process)
    problems += prepare_t3(name, values)
    applied = "again" if problems else _applied(values, process)
    if not problems:
        settings.remember(name)
    installed = state(name).get("installed", {})
    gone = any(set(installed.get(kind, [])) - set(items) for kind, items in tools.wanted(values).items())
    if gone or running_note(name).get("started") != needs_restart(name, values):
        problems.append(AfterRestart(f"Some changes need a restart. They apply after: krabice {name} restart"))
    elif limit_later:
        problems.append(AfterRestart(f"“{name}” uses more memory than that right now. The limit applies after: krabice {name} restart"))
    now, running = _access(values), running_note(name)
    less = less_access(running.get("folders", {}), now)
    # Those outside the home are still as they were at the start, whatever the settings said since.
    if fixed := [path for path in less_access(running.get("first_folders", {}), now) if path in less and not in_home(path)]:
        problems.append(AfterRestart(f"Folders outside your home change only with a new container. Until then, all programs keep their old access to "
                                     f"{listed([short(path) for path in fixed])}. To end it, run: krabice {name} restart"))
    if less := [path for path in less if in_home(path)]:
        problems.append(AfterRestart(f"Programs and containers that already use {listed([short(path) for path in less])} keep their old access until they end. "
                                     f"To be sure, run: krabice {name} restart"))
    problems += _newly_closed(name, values)
    _remember_running(name, applied=applied, folders=now)  # last: if a step fails, the next command still tells all this
    return problems


def folder_waits(name: str, path: Path) -> bool:
    """Whether this folder changes only with a restart: the krabice runs, and started with something else there."""
    now, first = _access(settings.load(name)), running_note(name).get("first_folders", {})
    return not in_home(path) and now.get(str(path)) != first.get(str(path)) and is_open(name, podman.inspect(name))


def sync(name: str, ports_too: bool = False) -> list[str]:
    """Bring a running krabice in line with its settings file. Does nothing for a stopped one. With
    `ports_too` it checks the ports even if the settings are the same."""
    with lock(name):
        values = settings.load(name)
        info = podman.inspect(name)
        if is_open(name, info):
            return values.warnings + _sync(name, values, info, ports_too)
        if not check_folders(values):
            settings.remember(name)
        return values.warnings


LABELS = "{{.Names}} {{.Pid}} " + " ".join('{{or (index .Labels "krabice.%s") "-"}}' % label for label in ("name", "workshop"))


def _repair(rows: list[list[str]]) -> dict[str, str]:
    """Tidy up after commands that were killed, and return the processes of the running krabice. Only
    containers with krabice's own label count, whatever their name is."""
    running, known = {}, settings.names()
    for found, process, name, workshop in rows:
        if workshop != "-":
            tools.remove_workshop(found, workshop)
        elif name in known and found == container(name):
            running[name] = process
        elif name in known and found == container(f"{name}.new"):
            with lock(name, wait=False) as locked:
                if locked:
                    run("podman", "rm", "--force", "--time", "0", found, why=f"Remove the half-made container of “{name}”, left by a killed command")
    for name in running:
        if not running_note(name).get("applied"):  # normal while it starts, and then it is locked
            with lock(name, wait=False) as locked:
                if locked and (info := podman.inspect(name)) and info["State"]["Running"] and not is_open(name, info):
                    show(f"“{name}” hasn't started completely")
                    _stop(name, info)
    return running


def sync_all(ends: str = "") -> list[str]:
    """Notice settings files that were changed in an editor, and tidy up after commands that were killed.
    The krabice that `ends` now anyway needs no note about a restart. If it goes on after all, the next command compares again and tells it."""
    result = run("podman", "ps", "--filter", "name=^krabice-", "--format", LABELS,
                 why="List the running krabice")
    running = _repair([line.split() for line in result.stdout.splitlines()])
    problems = []
    for name in settings.names():
        if name in running:
            try:
                if name != ends:
                    problems += [f"“{name}”: {problem}" for problem in _zone_changed(name)]
                if running_note(name).get("applied") == _applied(settings.load(name), int(running[name])):
                    continue
                before = running_note(name).get("folders", {})
                found = sync(name)
                if name == ends and any(isinstance(problem, AfterRestart) for problem in found):
                    with lock(name):
                        _remember_running(name, applied="again", folders=before)
                    found = [problem for problem in found if not isinstance(problem, AfterRestart)]
                problems += [f"“{name}”: {problem}" for problem in found]
            except KrabiceError as error:
                problems.append(f"“{name}”: {settings.still_working(name, error)}")
    return problems


def _port_services(name: str, values: settings.Settings, process: int) -> dict[str, tuple[list[str], str]]:
    """The port forwarder that each port needs: the name of its service, the command, and what it does."""
    def command(*words):
        return [sys.executable, "-I", str(HERE / "forward.py"), *map(str, words)]

    found, shared = {}, running_note(name).get("shared_ports", [])
    for entry in values["ports"]:
        inside, computer = entry["krabice"], entry["computer"]
        place = "for your whole network" if inside in shared else "at localhost"
        found[f"krabice-{name}-port-{inside}.service"] = (
            command("krabice-to-host", process, inside, computer, *(["network"] if inside in shared else [])),
            f"krabice: opens port {inside} of “{name}” {place}" + (f", as port {computer}" if computer != inside else ""))
    for port in values["network"]["host_ports"]:
        found[f"krabice-{name}-host-{port}.service"] = (
            command("host-to-krabice", process, port), f"krabice: lets “{name}” use port {port} of this computer")
    return found


def _running_services(name: str) -> dict[str, str]:
    """The port forwarders of this krabice that run now, with their commands."""
    result = run("systemctl", "--user", "show", "--property=Id,ExecStart", f"krabice-{name}-*.service",
                 why=f"List the open ports of “{name}”")
    found = {}
    for block in result.stdout.split("\n\n"):
        unit, command = re.search(r"^Id=(.*)$", block, re.M), re.search(r"argv\[\]=(.*?) ; ignore_errors=", block)
        if unit and command and re.fullmatch(rf"krabice-{name}-(port|host)-\d+\.service", unit[1]):
            found[unit[1]] = command[1]
    return found


def _sync_ports(name: str, values: settings.Settings, process: int) -> list[str]:
    """Start and stop port forwarders, so exactly the wanted ports are open. They also end by themselves with the krabice."""
    wanted, present, problems = _port_services(name, values, process), _running_services(name), []
    if old := [unit for unit, command in present.items() if unit not in wanted or command != " ".join(wanted[unit][0])]:
        run("systemctl", "--user", "stop", *old, why=f"Close removed or changed ports of “{name}”", check="A port couldn't be closed.")
    t3_pages = t3_ports()
    for unit, (command, description) in wanted.items():
        if unit in present and unit not in old:
            continue
        kind, port = unit.removesuffix(".service").split("-")[-2:]
        if kind == "host" and int(port) in t3_pages:
            problems.append(f"Port {port} is the page of T3 of one of your krabice, so “{name}” can't use it.")
            continue
        result = run("systemd-run", "--user", "--collect", "--quiet", f"--unit={unit}", f"--description={description}", "--property=Type=notify",
                     *command, why=f"Start a port forwarder: {description.partition(': ')[2]}")
        if result.returncode:
            problems.append(_port_problem(name, kind, command, result.stderr))
    return problems


def _port_problem(name: str, kind: str, command: list[str], reason: str) -> str:
    if kind == "host":
        return f"Port {command[-1]} of this computer couldn't be connected. Probably a program in “{name}” uses the same number already."
    _, inside, computer, *_ = command[command.index("krabice-to-host") + 1:]
    if not port_is_free(int(computer)):
        return (f"Port {inside} couldn't be opened, because {who_uses(int(computer))} on your computer uses {computer}. "
                f"Choose another number with: krabice {name} port add {inside} --as <number>")
    return f"Port {inside} couldn't be opened: {(reason.strip().splitlines() or ['no reason was given'])[0]}"


def add_folder(name: str, path: Path, readonly: bool) -> str:
    real = folders.check_folder(path)
    access = "read" if readonly else "write"

    def edit(document):
        for entry in document.get("folders", []):
            if expand(entry["path"]) == real:
                if entry.get("access", "write") == access:
                    raise KrabiceError(f"{short(real)} is already in the krabice.")
                entry["access"] = access
                return
        settings.add_entry(document, "folders", {"path": short(real), "access": access})

    settings.change(name, edit)
    return short(real)


def remove_folder(name: str, path: Path) -> str:
    # The folder may be gone or replaced by a link, so compare both the typed and the real path.
    wanted = {Path(os.path.abspath(path.expanduser())), path.expanduser().resolve()}

    def matches(entry):
        return expand(entry["path"]) in wanted

    if not any(matches(entry) for entry in settings.load(name)["folders"]):
        raise KrabiceError(f"{short(Path(os.path.abspath(path.expanduser())))} isn't in this krabice. See its folders with: krabice {name}")
    settings.change(name, lambda document: settings.remove_entry(document, "folders", matches))
    return short(sorted(wanted)[0])


def suggest_port(name: str, port: int) -> int:
    """A free number on the computer for a port inside: the same one, or one above."""
    return free_port(max(port, 1024), ports_in_use() | set(podman.published_ports()) | {settings.load(name)["t3"]["port"]})


def add_port(name: str, port: int, computer: int) -> None:
    """Open a port, or give an opened one another number on the computer."""
    if port == network.T3_PORT:
        raise KrabiceError(f"{port} is T3's own page. Open it with: krabice {name} open")
    values = settings.load(name)
    before = next((entry["computer"] for entry in values["ports"] if entry["krabice"] == port), None)
    if computer == before:
        return
    if computer in ports_in_use() or not port_is_free(computer):
        raise KrabiceError(f"Port {computer} is already used on your computer. {suggest_port(name, computer)} is free.")

    def edit(document):
        for entry in document.get("ports", []):
            if entry["krabice"] == port:
                entry["computer"] = computer
                return
        settings.add_entry(document, "ports", {"krabice": port, "computer": computer})

    settings.change(name, edit)


def share_port(name: str, port: int, on: bool) -> None:
    """Whether other devices in the network can open a port. Only remembered until the krabice stops."""
    with lock(name):
        shared = running_note(name).get("shared_ports", [])
        if on != (port in shared):
            _remember_running(name, shared_ports=[*shared, port] if on else [other for other in shared if other != port])


def shared_ports(name: str) -> list[int]:
    return running_note(name).get("shared_ports", [])


def add_host_port(name: str, port: int) -> None:
    if port in t3_ports():
        raise KrabiceError(f"{port} is the page of T3 of one of your krabice, so no krabice can use it.")
    ports = settings.load(name)["network"]["host_ports"]
    if port in ports:
        raise KrabiceError(f"“{name}” can already use port {port} of your computer.")
    set_option(name, "network.host_ports", [*ports, port])


def remove_host_port(name: str, port: int) -> None:
    ports = settings.load(name)["network"]["host_ports"]
    if port not in ports:
        raise KrabiceError(f"“{name}” doesn't use port {port} of your computer.")
    set_option(name, "network.host_ports", [other for other in ports if other != port])


def remove_port(name: str, port: int) -> None:
    if not any(entry["krabice"] == port for entry in settings.load(name)["ports"]):
        raise KrabiceError(f"Port {port} isn't open in this krabice.")
    settings.change(name, lambda document: settings.remove_entry(document, "ports", lambda e: e["krabice"] == port))


def set_option(name: str, option: str, value) -> None:
    settings.change(name, lambda document: settings.set_option(document, option, value))


# ---------------------------------------------------------------- software

def install_software(name: str, packages: list[str], scripts: list[str], confirm, allow, save) -> bool:
    """Install into the container, running or not. `confirm` gets the size, `save` changes the settings.
    With the internet off, `allow` gets the servers that have to be open meanwhile."""
    with lock(name):
        values = settings.load(name)
        started = not is_open(name, podman.inspect(name))
        # With the whole internet open, Debian's servers are open too.
        what = {"packages": packages, "scripts": scripts}
        closed, before = not values["network"]["internet"], {key: running_note(name).get(key, "") for key in ("applied", "rules")}
        servers = [site for site in dict.fromkeys(tools.install_sites(**what)) if not network.is_allowed(values["network"], site)]
        if closed and servers and not allow(servers):
            return False
        try:
            if started:
                _stop(name)
                prepare(name, values)
            if closed:
                if not started:  # if this command is killed, the next one sees that the rules aren't as they should be
                    _remember_running(name, applied="", rules="")
                _open_debian(name, values, what)
            if packages and not confirm(tools.package_size(name, packages)):
                return False
            tools.install(name, what, values)
            save()
            _installed(name, what)
        finally:
            if started:
                _stop(name)
            elif closed:
                tools.set_network(name, values["network"], why=f"Block the package servers for “{name}”")
                _remember_running(name, **before)
    return True


def check_packages(packages: list[str]) -> None:
    for package in packages:
        if not PACKAGE.fullmatch(package):
            raise KrabiceError(f"“{package}” isn't a Debian package name. For example: gnuplot")


def add_packages(name: str, packages: list[str], confirm, allow) -> bool:
    """Install all of them, or none."""
    check_packages(packages)
    before = settings.load(name)["software"]["apt"]
    if there := [package for package in packages if package in before]:
        raise KrabiceError(f"{listed(there)} {'is' if len(there) == 1 else 'are'} already installed in “{name}”.")
    return install_software(name, packages, [], confirm, allow, lambda: _change_list(name, "software.apt", add=packages))


def new_rules(name: str, values: settings.Settings | None = None) -> set[str]:
    """What the bundles loosen without the owner's agreement: the settings file or a bundle was edited."""
    return tools.container_rules(values or settings.load_working(name)) - set(state(name).get("container_rules", []))


def agree_to_rules(name: str, rules: set[str]) -> None:
    with lock(name):
        if rules - (known := set(state(name).get("container_rules", []))):
            note(name, container_rules=sorted(known | rules))


def _forget_rules(name: str) -> None:
    """Ask again when something else needs them later."""
    with lock(name):
        if agreed := state(name).get("container_rules"):
            note(name, container_rules=sorted(tools.container_rules(settings.load(name)) & set(agreed)) or None)


def needs_other_container(name: str, bundle: bundles.Bundle, place: str = "") -> bool:
    """Whether a bundle loosens something that the present container doesn't allow. It is installed with a new one then.
    `place` is the folder that the owner chose for it."""
    if not bundle.rules:
        return False
    info, values = podman.inspect(name), settings.load(name)
    values["software"]["bundles"].append(bundle.key)
    if place:
        values["software"]["folders"][bundle.key] = place
    return not info or info["Config"]["Labels"].get("krabice.options") != fingerprint(container_options(name, values))


def add_bundle(name: str, key: str, confirm, allow, place: str = "") -> bool:
    bundle = bundles.load(key)
    if bundle.agent:
        raise KrabiceError(f"{bundle.name} is an agent. Add it with: krabice {name} agent add {key}")
    if key in settings.load(name)["software"]["bundles"]:
        raise KrabiceError(f"{bundle.name} is already in “{name}”.")
    tools.fill(bundle)

    def save():
        if place:
            settings.change(name, lambda document: settings.set_option(document, f"software.folders.{key}", place))
        _change_list(name, "software.bundles", add=[key])

    scripts = [key] if bundle.script and not bundle.shared else []
    if not bundle.packages and not scripts or needs_other_container(name, bundle, place):
        save()
        return True
    return install_software(name, bundle.packages, scripts, confirm, allow, save)


def remove_software(name: str, kind: str, items: list[str]) -> None:
    """Remove all of them, or none."""
    before = settings.load(name)["software"][kind]
    if missing := [item for item in items if item not in before]:
        raise KrabiceError(f"{listed(missing)} {'is' if len(missing) == 1 else 'are'}n't installed in “{name}”. See what is with: krabice {name} {'apt' if kind == 'apt' else 'bundle'}")
    _change_list(name, f"software.{kind}", remove=items)
    _forget_rules(name)


def add_agent(name: str, key: str) -> None:
    bundle = bundles.load(key)
    if not bundle.agent:
        raise KrabiceError(f"{bundle.name} isn't an agent. Install it with: krabice {name} bundle install {key}")
    if key in settings.load(name)["agents"]:
        raise KrabiceError(f"“{name}” may already use {bundle.name}.")
    tools.fill(bundle)
    _change_list(name, "agents", add=[key])


def remove_agent(name: str, key: str) -> None:
    if key not in settings.load(name)["agents"]:
        raise KrabiceError(f"“{name}” doesn't use {key}. See its agents with: krabice {name}")
    _change_list(name, "agents", remove=[key])
    _forget_rules(name)


def _change_list(name: str, option: str, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
    items = settings.load(name).values
    for part in option.split("."):
        items = items[part]
    items = [item for item in items if item not in remove] + list(add)
    settings.change(name, lambda document: settings.set_option(document, option, items))


def used_by(key: str) -> list[str]:
    """Which krabice may use an agent."""
    found = []
    for name in settings.names():
        try:
            if key in settings.load_working(name)["agents"]:
                found.append(name)
        except KrabiceError:
            continue
    return found


# ---------------------------------------------------------------- stopping and deleting

def _stop(name: str, info: dict | None = None) -> None:
    info = info or podman.inspect(name)
    if info and info["State"]["Running"]:
        run("podman", "stop", "--time", "10", container(name), why=f"Stop “{name}”", check="The krabice couldn't be stopped.")
    _forget_running(name)


def _forget_running(name: str) -> None:
    if (noted := RUNTIME / f"{name}.json").exists():
        show(f"Delete the settings that “{name}” ran with", f"> delete {short(noted)}")
        noted.unlink()


def stop(name: str) -> bool:
    must_exist(name)
    with lock(name):
        info = podman.inspect(name)
        _stop(name, info)
        return bool(info and info["State"]["Running"])


def branches(name: str, remove: dict[str, list[str]] | None = None, measure: bool = False) -> dict:
    """The agents' branches and T3's project copies, in a running krabice. Removes the merged copies in
    `remove`, which has for each copy the files that may be lost with it. With `measure`
    each copy also has its size, its last use, and what would be lost."""
    values = settings.load_working(name)
    request = {
        "copies": str(t3_data(name) / "worktrees"), "database": str(t3_data(name) / "userdata/statev2.sqlite"),
        "busy_threads": krabice_idle.BUSY_THREADS,
        "projects": [folder["path"] for folder in values.folders if not folder["readonly"]],
        "email": agent(name, values)[1], "remove": remove or {}, "measure": measure or bool(remove),
    }
    result = execute(name, "python3", "-I", "-", json.dumps(request), stdin=(HERE / "worktrees.py").read_text(),
                     why=f"List the agents' branches in “{name}” (input: krabice's program worktrees.py)", check="Git didn't answer.", timeout=300)
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise KrabiceError("The agents' branches couldn't be checked.") from None


def clean(name: str, choose) -> dict:
    """Delete merged project copies of T3. `choose` gets all copies, and returns the ones to delete.
    Starts the krabice for it if needed, without T3."""
    must_exist(name)
    with lock(name):
        started = not is_open(name, podman.inspect(name))
        try:
            if started:
                _stop(name)
                prepare(name, settings.load_working(name))
            found = branches(name, measure=True)["left"]
            chosen = choose([copy for copy in found if copy["path"]])
            if not chosen:
                return {"removed": [], "left": found}
            return branches(name, {copy["path"]: [file["name"] for file in copy["lost"]] for copy in chosen})
        finally:
            if started:
                _stop(name)


def unfinished_work(name: str) -> list[dict] | None:
    """T3's project copies with work that isn't merged or committed, or with files that Git doesn't know
    or that can't be read.
    None if it couldn't be checked."""
    with lock(name):
        info, started = podman.inspect(name), False
        try:
            if not (t3_data(name) / "worktrees").is_dir():
                return []
            if not (info and info["State"]["Running"]):
                started = True
                prepare(name, settings.load_working(name))
            return [copy for copy in branches(name, measure=True)["left"] if copy["path"] and (copy["unsaved"] or copy["lost"] or copy["closed"] or not copy["merged"])]
        except KrabiceError:
            return None
        finally:
            if started:
                _stop(name)


def delete(name: str) -> None:
    """Remove the container and the krabice's own data. Project folders are never touched."""
    must_exist(name)
    data = data_folder(name)
    with lock(name):
        _stop(name)
        if podman.inspect(name):
            run("podman", "rm", container(name), why=f"Remove the container of “{name}”", check="The container couldn't be removed.")
        for half in ("old", "new"):  # left by an interrupted command
            if leftover(name, half, f"Check for a leftover container of “{name}”"):
                run("podman", "rm", "--force", "--time", "0", container(f"{name}.{half}"), why=f"Remove the leftover container of “{name}”", check="An old container couldn't be removed.")
        # The real project folders are mounted below this folder. Nothing is deleted while one is left.
        left = podman.in_podman(HERE / "mounts.py", {"clear": str(data)}, f"Disconnect all folders from “{name}”")
        points = [line.split()[4] for line in Path("/proc/self/mountinfo").read_text().splitlines()]
        left += [point for point in points if (point + "/").startswith(f"{data}/")]
        if left:
            raise KrabiceError(
                "Nothing was deleted, because these folders are still connected:\n  " + "\n  ".join(left)
                + "\n  Restart the computer and delete the krabice again."
            )
        if data.is_symlink() or data.parent != DATA / "krabice":
            raise KrabiceError(f"Nothing was deleted, because {short(data)} isn't an ordinary folder.")
        if data.exists():
            # A fresh namespace that starts from the computer's normal view, where no project is mounted
            # below this folder. Never do this inside `podman unshare`.
            run("unshare", "--user", "--map-auto", "--map-root-user", "--mount",
                "rm", "-rf", "--one-file-system", "--", data, timeout=600,
                why=f"Delete the data of “{name}”",
                check="The krabice's data couldn't be removed completely. Delete the krabice again.")
        tools.remove_gradle_folder(name)
        tools.delete_t3_backups(name)
        # The last step, so that after any problem before it the krabice can be deleted again.
        settings_file(name).unlink()
        show(f"Delete the settings of “{name}”", f"> delete {short(settings_file(name))}")
