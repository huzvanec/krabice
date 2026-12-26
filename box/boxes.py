"""Creating, opening, changing, stopping and deleting boxes.

The commands and the screen both call the functions in this file.
"""

import hashlib
import http.client
import json
import os
import re
import shlex
import socket
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

from box import folders, network, podman, settings, templates, tools
from box.common import (
    CONFIG, DATA, HOME, RUNTIME, BoxError, box_data, check_name, expand, lock, settings_file, short, show, write_file,
)
from box.image import box_idle
from box.podman import container, execute, run

HERE = Path(__file__).parent
FIRST_PORT = 4101


# ---------------------------------------------------------------- what is known about a box

def home(name: str) -> Path:
    return box_data(name) / "home"


def t3_data(name: str) -> Path:
    return box_data(name) / "t3"


def must_exist(name: str) -> None:
    if name not in settings.names():
        raise BoxError(f"There is no box called “{name}”. See all boxes with: box list")


def state(name: str) -> dict:
    """Small notes box keeps for itself, out of the agent's reach."""
    try:
        return json.loads((box_data(name) / "state.json").read_text())
    except (OSError, ValueError):
        return {}


def note(name: str, **changes) -> None:
    write_file(box_data(name) / "state.json", json.dumps({**state(name), **changes}))


def is_open(name: str, info: dict | None) -> bool:
    """Running, with folders and network rules in place and T3 allowed to start."""
    return bool(info and info["State"]["Running"]) and execute(name, "test", "-e", "/run/box/start").returncode == 0


def address(name: str, port: int) -> str:
    return f"http://{name}.localhost:{port}"


def busy_agents(name: str) -> int | None:
    """How many agents are working or waiting for an answer. None if that isn't clear."""
    database = t3_data(name) / "userdata" / "statev2.sqlite"
    try:
        if not stat.S_ISREG(os.lstat(database).st_mode):
            return None
        return box_idle.busy_agents(database)
    except FileNotFoundError:
        return 0
    except sqlite3.Error:
        return None


def idle_note(name: str) -> dict:
    """What the script in the box noted last: until when it runs, or why it stopped. The agent can
    write there too, so nothing in it is trusted."""
    try:
        file = os.open(t3_data(name) / "box-status.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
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
        except BoxError as error:
            row["kind"], row["status"] = "problem", "problem: " + str(error).splitlines()[0]
            continue
        if info and info["State"]["Running"]:
            row["kind"], row["status"] = _status(name)
            row["memory"] = _memory(info)
            row["address"] = address(name, port)
    return rows


def _disk(name: str) -> int:
    result = run("du", "-skx", "--total", home(name), t3_data(name))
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
    raise BoxError("No free port was found.")


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def port_becomes_free(port: int, seconds: float = 3) -> bool:
    """Podman's network helper can hold the port for a moment after its container has stopped."""
    end = time.monotonic() + seconds
    while not port_is_free(port):
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def ports_in_use(except_for: str = "") -> set[int]:
    """Computer ports that any box has in its settings."""
    taken = set()
    for name in settings.names():
        if name != except_for:
            try:
                values = settings.load_working(name)
            except BoxError:
                continue
            taken |= {values["t3"]["port"], *(entry["computer"] for entry in values["ports"])}
    return taken


def create(name: str, folder: Path | None, mode: str, idle: str, git_name: str, git_email: str,
           chosen: list[str] = (), places: dict | None = None) -> None:
    check_name(name)
    with lock("all"):
        if name in settings.names():
            raise BoxError(f"The box “{name}” exists already. Open it with: box {name} open")
        if box_data(name).exists() or podman.inspect(name):
            raise BoxError(
                f"Data of an earlier box called “{name}” is still there: {short(box_data(name))}. "
                "Choose another name, or move that folder away."
            )
        values = settings.defaults()
        values["idle"] = idle
        values["network"]["mode"] = mode
        values["git"] = {"name": git_name, "email": git_email}
        values["tools"].update(templates=list(chosen), folders=places or {})
        values["t3"].update(name=name, port=free_port(FIRST_PORT, ports_in_use()))
        values["ports"] = []
        values["folders"] = []
        if folder:
            values["folders"] = [{"path": short(folders.check_folder(folder)), "access": "write"}]
        text = settings.new_document(values)
        settings.check(settings.parse(text, name), name)
        for path in (box_data(name), home(name), t3_data(name)):
            show(f"# create {short(path)}")
            path.mkdir(parents=True, mode=0o700)
        write_file(settings_file(name), text)
        settings.remember(name)
    podman.base_image()


# ---------------------------------------------------------------- starting

def tools_hub(name: str) -> Path:
    """What the box sees as /opt/box. The box can't write to the hub itself."""
    return box_data(name) / "tools"


def connections(values: settings.Settings) -> list[dict]:
    """Every folder this box may see: the owner's at their real paths, and those of box itself."""
    return [*({**folder, "target": folder["path"]} for folder in values.folders), *tools.connections(values)]


def outside(values: settings.Settings) -> list[dict]:
    """Folders outside the home. They are part of the container and can't change while it runs."""
    return [folder for folder in connections(values)
            if not any(Path(folder["target"]).is_relative_to(place) for place in (HOME, templates.IN_BOX))]


def own_folders(name: str) -> list[str]:
    return [str(t3_data(name))] if t3_data(name).is_relative_to(HOME) else []


def container_options(name: str, values: settings.Settings) -> list[str]:
    """Everything Podman can't change later. A difference here means a new container."""
    options = [
        "--hostname", name, "--label", f"box.name={name}",
        "--userns=keep-id", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--init",
        "--passwd-entry", f"$USERNAME:*:$UID:$GID::{HOME}:/bin/bash",
        # Podman passes proxy variables on, and T3 prints a sign-in link that logs would keep.
        "--http-proxy=false", "--log-driver=none",
        "--network=pasta", "--dns=127.0.0.1", "--publish", f"127.0.0.1:{values['t3']['port']}:{network.T3_PORT}",
        "--tmpfs", "/run/box:rw,mode=0755,size=4m",
        "--env", f"HOME={HOME}", "--env", f"T3CODE_HOME={t3_data(name)}",
        "--mount", f"type=bind,source={home(name)},destination={HOME},bind-propagation=rslave",
        "--mount", f"type=bind,source={t3_data(name)},destination={t3_data(name)}",
        "--mount", f"type=bind,source={tools_hub(name)},destination={templates.IN_BOX},bind-propagation=rslave,ro=true",
        "--workdir", str(HOME),
    ]
    for folder in outside(values):
        rights = ",ro=true" if folder["readonly"] else ""
        options += ["--mount", f"type=bind,source={folder['path']},destination={folder['path']}{rights}"]
    return options


def fingerprint(options: list[str]) -> str:
    return hashlib.sha256("\0".join(options).encode()).hexdigest()[:16]


def ensure_container(name: str, values: settings.Settings, image: str = "") -> dict:
    """Create the container, or replace a stopped one if something changed or was removed.

    Returns what still has to be installed. The old container stays until the new one is complete.
    With `image` there is always a new one, and the old one is kept as `<name>.old`.
    """
    options = container_options(name, values)
    for option in (str(HOME), *(folder["path"] for folder in outside(values))):
        if "," in option or ":" in option:
            raise BoxError(f"Podman can't use “{option}”, because its name contains a comma or a colon. Rename it.")
    info, wanted, have = podman.inspect(name), tools.wanted(values), state(name).get("installed", {})
    current = bool(info) and info["Config"]["Labels"].get("box.recipe") == podman.recipe()
    if (current and not image and info["Config"]["Labels"].get("box.options") == fingerprint(options) and have.get("id") == info["Id"]
            and all(set(have[kind]) <= set(wanted[kind]) for kind in wanted)):
        return {kind: [item for item in wanted[kind] if item not in have[kind]] for kind in wanted}

    if info and not current and not image:  # box itself is newer, and so may be T3
        tools.back_up_t3(name, t3_data(name))
    keep_old, image, fresh = bool(image), image or podman.base_image(), f"{name}.new"
    if run("podman", "container", "exists", container(fresh)).returncode == 0:
        run("podman", "rm", "--force", "--time", "0", container(fresh), check="A half-made container couldn't be removed.")
    run("podman", "create", "--name", container(fresh), "--label", f"box.options={fingerprint(options)}", *options, image,
        check="The container couldn't be created.")
    try:
        if any(wanted.values()):
            mount(name, [])
            run("podman", "start", container(fresh), check="The container couldn't be started.")
            tools.set_network(fresh, values["network"], [*tools.DEBIAN, *tools.sites(values)])
            tools.install(fresh, wanted, values)
            run("podman", "stop", "--time", "2", container(fresh), check="The container couldn't be stopped.")
    except BaseException as error:
        run("podman", "rm", "--force", "--time", "0", container(fresh))
        if isinstance(error, BoxError) and info:
            raise BoxError(f"{error}\n  The old container is unchanged. Undo the last change to use it again.") from None
        raise
    if info and keep_old:
        run("podman", "rename", container(name), container(f"{name}.old"), check="The old container couldn't be renamed.")
    elif info:
        run("podman", "rm", container(name), check="The old container couldn't be removed.")
    run("podman", "rename", container(fresh), container(name), check="The new container couldn't be renamed.")
    note(name, installed={"id": podman.inspect(name)["Id"], **wanted})
    return {kind: [] for kind in wanted}


def check_folders(values: settings.Settings) -> dict[str, str]:
    """Problems by folder. Settings can be edited by hand, and a folder can be replaced by a link."""
    problems = {}
    for folder in values.folders:
        path = Path(folder["path"])
        try:
            real = folders.check_folder(path)
            if real != path:
                problems[folder["path"]] = f"{short(path)} is a link to {short(real)}. Add the real folder instead."
        except BoxError as error:
            problems[folder["path"]] = str(error)
    return problems


def mount(name: str, wanted: list[dict]) -> list[str]:
    """Make these the only folders connected to the box."""
    tools.make(tools_hub(name))
    hubs = [(home(name), HOME, own_folders(name)), (tools_hub(name), templates.IN_BOX, [])]
    return podman.in_podman(HERE / "mounts.py", {"hubs": [
        {"hub": str(hub), "inside_box": str(place), "own": own,
         "folders": [folder for folder in wanted if Path(folder["target"]).is_relative_to(place)]}
        for hub, place, own in hubs]})


def connect_folders(name: str, values: settings.Settings) -> list[str]:
    """Connect the folders in the home, disconnect all others. Folders with a problem are left out."""
    bad = check_folders(values)
    wanted, chosen = [], {folder["path"] for folder in values.folders}
    for folder in connections(values):
        if folder["path"] not in bad:
            wanted.append(folder)
            if folder["path"] in chosen and not folder["readonly"]:
                wanted += [{**place, "target": place["path"]} for place in folders.git_folders(Path(folder["path"]))]
    unique = {folder["target"]: folder for folder in reversed(wanted)}  # what the owner chose comes first
    return [*bad.values(), *mount(name, list(unique.values()))]


def prepare(name: str, values: settings.Settings) -> int:
    """Start the container with its protections and tools, but don't let T3 start yet."""
    if problems := check_folders(values):
        raise _folder_problem(name, problems.values())
    for template in tools.chosen(values):
        tools.fill(template)
    if not port_becomes_free(values["t3"]["port"]):
        raise BoxError(
            f"Port {values['t3']['port']} is used by another program. Close that program, "
            f"or change “port” under [t3] with: box {name} edit"
        )
    mount(name, [])
    missing = ensure_container(name, values)
    run("podman", "start", container(name), check="The container couldn't be started.")
    if any(missing.values()):  # before the box can see folders and logins
        tools.set_network(name, values["network"], [*tools.DEBIAN, *tools.sites(values)])
        try:
            tools.install(name, missing, values)
            _installed(name, missing)
        except BoxError as error:  # the box is still useful without it
            values.warnings.append(str(error))
    tools.set_network(name, values["network"], tools.sites(values))
    if problems := connect_folders(name, values):
        raise _folder_problem(name, problems)
    return podman.inspect(name)["State"]["Pid"]


def _folder_problem(name: str, problems) -> BoxError:
    return BoxError(
        "The box didn't start, because a folder can't be connected:\n  " + "\n  ".join(problems)
        + f"\n  Fix it, or remove the folder with: box {name} folder remove <folder>"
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


STOP_BUTTON = {"id": "box-stop", "name": "Stop box", "command": "box-stop", "icon": "configure", "runOnWorktreeCreate": False}
T3_DEFAULTS = CONFIG / "t3-settings.json"
# What belongs to one box, or could hold a login or a path.
NOT_SAVED = re.compile(r"environmentName|defaultTheme.*|.*(project(?!Scripts$)|secret|token|password|credential|api_?key|header|"
                       r"env$|environment$|host|migrated|folded|dismissed|director).*", re.I)


def _first_t3_settings(name: str) -> None:
    """Once per box, while T3 is off: the button that stops the box, and the owner's saved T3 settings."""
    if state(name).get("t3_settings"):
        return
    wanted = {}
    if T3_DEFAULTS.exists() and not state(name).get("signed_in"):  # only for a new box
        try:
            wanted = json.loads(T3_DEFAULTS.read_text())
        except ValueError:
            raise BoxError(f"{short(T3_DEFAULTS)} isn't valid. Delete it, and save the T3 settings of a box again.") from None
    scripts = [script for script in wanted.get("defaultProjectScripts", []) if script.get("id") != STOP_BUTTON["id"]]
    execute(name, "box-t3-settings", stdin=json.dumps({**wanted, "defaultProjectScripts": [*scripts, STOP_BUTTON]}),
            note="with the button “Stop box”" + (" and your saved T3 settings" if wanted else ""),
            check="T3's settings couldn't be prepared.")
    note(name, t3_settings=True)


def without_private(value):
    """T3 settings without anything that belongs to one box, or that could be a login or a path."""
    if isinstance(value, dict):
        kept = {key: without_private(item) for key, item in value.items() if not NOT_SAVED.fullmatch(key)}
        return {key: item for key, item in kept.items() if item is not None and (item != {} or value[key] == {})}
    if isinstance(value, list):
        return [item for item in map(without_private, value) if item is not None]
    if isinstance(value, str) and (value.startswith(("/", "~")) or str(HOME) in value):
        return None
    return value


def save_t3_settings(name: str) -> None:
    """Use this box's T3 settings for new boxes."""
    try:
        file = os.open(t3_data(name) / "userdata/settings.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with open(file) as opened:
            found = json.load(opened)
    except (OSError, ValueError):
        raise BoxError(f"{name} has no T3 settings yet. Open it once with: box {name} open") from None
    write_file(T3_DEFAULTS, json.dumps(without_private(found), indent=2) + "\n")


def prepare_t3(name: str, values: settings.Settings) -> list[str]:
    """Give T3 its name, theme and projects. Works while T3 runs and before it starts."""
    done, problems = state(name), []
    execute(name, "box-home", stdin=json.dumps(tools.home_files(values)), note="with links to skills and instructions",
            check="The agents' instructions couldn't be put into the box.")
    wanted = {"t3_name": values["t3"]["name"], "t3_theme": values["t3"]["theme"]}
    if done.get("t3_name") != wanted["t3_name"]:
        if execute(name, "t3", "environment", "name", "--", wanted["t3_name"]).returncode:
            problems.append("T3 didn't accept the box's name.")
        else:
            note(name, t3_name=wanted["t3_name"])
    if done.get("t3_theme", "") != wanted["t3_theme"]:
        command = ["set", "--", wanted["t3_theme"]] if wanted["t3_theme"] else ["clear"]
        if execute(name, "t3", "theme", *command).returncode:
            problems.append(f"T3 doesn't know the theme “{wanted['t3_theme']}”.")
        else:
            note(name, t3_theme=wanted["t3_theme"])
    projects = done.get("projects", [])
    for folder in values.folders:
        if not folder["readonly"] and folder["path"] not in projects:
            result = execute(name, "t3", "project", "add", "--", folder["path"])
            if result.returncode and "AlreadyExists" not in result.stdout + result.stderr:
                problems.append(f"T3 couldn't add the project {short(folder['path'])}. Add it in T3 yourself.")
            else:
                projects = [*projects, folder["path"]]
                note(name, projects=projects)
    return problems


def open_box(name: str, sign_in: bool = False) -> tuple[str, list[str]]:
    """Start the box if needed. Returns the address to show in the browser, and warnings."""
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
        else:
            warnings += _sync(name, values, info)
        link = address(name, values["t3"]["port"])
        if sign_in or not state(name).get("signed_in"):
            link += _pairing(name)
            note(name, signed_in=True)
        return link, warnings


def why_stopped(name: str) -> str:
    """Why the box stopped without the owner using `box`, if it did."""
    found = idle_note(name)
    if "stopped" not in found:
        return ""
    when = time.strftime("%d %B at %H:%M", time.localtime(found["stopped"])).lstrip("0")
    if found["why"] == "button":
        return f"The box was stopped with the button in T3 on {when}."
    return f"The box stopped by itself on {when}, because nobody used it. Change that with: box {name} idle <time>"


def start(name: str, values: settings.Settings) -> None:
    """Start a stopped box completely. Adds warnings to the settings."""
    try:
        process = prepare(name, values)
        backups, problems = tools.back_up(name, values, state(name).get("backups", {}))
        note(name, backups=backups)
        values.warnings += problems + tools.variables(name, values)[1]
        _first_t3_settings(name)
        values.warnings += prepare_t3(name, values)
        _set_idle(name, values)
        execute(name, "box-start", stdin=environment(name, values), root=True, check="T3 couldn't be started.",
                note="with the agent's Git name, logins and other variables")
        _wait_for_t3(name, values["t3"]["port"], process)
        values.warnings += _sync_ports(name, values, process)
    except BaseException:
        _stop(name)
        raise
    _applied(name, values, process)
    write_file(RUNTIME / name / "started", needs_restart(name, values))


def _set_idle(name: str, values: settings.Settings) -> None:
    rules = {"seconds": settings.IDLE[values["idle"]], "ports": [entry["box"] for entry in values["ports"]]}
    execute(name, "sh", "-c", "cat > /run/box/idle.new && mv /run/box/idle.new /run/box/idle", stdin=json.dumps(rules),
            note="with the time after which an idle box stops", root=True, check="The idle time couldn't be set.")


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
    raise BoxError(f"T3 didn't start. Try again, and look inside the box with: box {name} shell")


def _pairing(name: str) -> str:
    """The last part of a one-time sign-in link. Never print the command's output on errors."""
    result = execute(name, "t3", "pair")
    found = re.search(r"/pair#token=[\w-]+", result.stdout)
    if not found:
        raise BoxError(f"T3 is running, but gave no sign-in link. Try again with: box {name} open --sign-in")
    return found[0]


# ---------------------------------------------------------------- changing a running box

def needs_restart(name: str, values: settings.Settings) -> str:
    """Changes when something changed that a running box can't take over."""
    return fingerprint([*container_options(name, values), environment(name, values)])


def _applied(name: str, values: settings.Settings, process: int) -> None:
    text = json.dumps([process, values.values])
    write_file(RUNTIME / name / "applied", hashlib.sha256(text.encode()).hexdigest())


def _is_applied(name: str, values: settings.Settings, process: int) -> bool:
    text = json.dumps([process, values.values])
    try:
        return (RUNTIME / name / "applied").read_text() == hashlib.sha256(text.encode()).hexdigest()
    except OSError:
        return False


def _sync(name: str, values: settings.Settings, info: dict) -> list[str]:
    process = info["State"]["Pid"]
    if _is_applied(name, values, process):
        return []
    # Network first: a stricter rule shouldn't wait for anything else.
    tools.set_network(name, values["network"], tools.sites(values))
    problems = connect_folders(name, values)
    _set_idle(name, values)
    problems += _sync_ports(name, values, process)
    problems += prepare_t3(name, values)
    if not problems:
        _applied(name, values, process)
        settings.remember(name)
    installed = state(name).get("installed", {})
    gone = any(set(installed.get(kind, [])) - set(items) for kind, items in tools.wanted(values).items())
    started = RUNTIME / name / "started"
    if gone or not started.exists() or started.read_text() != needs_restart(name, values):
        problems.append(f"Some changes need a restart. They apply after: box {name} stop, then box {name} open")
    return problems


def sync(name: str) -> list[str]:
    """Bring a running box in line with its settings file. Does nothing for a stopped one."""
    with lock(name):
        values = settings.load(name)
        info = podman.inspect(name)
        if is_open(name, info):
            return values.warnings + _sync(name, values, info)
        if not check_folders(values):
            settings.remember(name)
        return values.warnings


def sync_all() -> list[str]:
    """Notice settings files that were changed in an editor."""
    result = run("podman", "ps", "--filter", "label=box.name", "--format", "{{.Names}} {{.Pid}}")
    running = dict(line.removeprefix("box-").split() for line in result.stdout.splitlines())
    problems = []
    for name in settings.names():
        if name in running:
            try:
                if _is_applied(name, settings.load(name), int(running[name])):
                    continue
                problems += [f"{name}: {problem}" for problem in sync(name)]
            except BoxError as error:
                problems.append(f"{name}: {error}\n  The last working settings stay in use.")
    return problems


def _forwarder(file: Path) -> int | None:
    """The process that opens a port, if it is still alive and really ours."""
    try:
        process = int(file.read_text())
        command = Path(f"/proc/{process}/cmdline").read_bytes().split(b"\0")
    except (OSError, ValueError):
        return None
    return process if str(HERE / "forward.py").encode() in command else None


def _end(helper: int) -> None:
    podman.show_command(["kill", helper])
    os.kill(helper, 15)


def _sync_ports(name: str, values: settings.Settings, process: int) -> list[str]:
    folder, problems = RUNTIME / name, []
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    wanted = {f"port-{process}-{entry['box']}-{entry['computer']}": entry for entry in values["ports"]}
    for file in folder.glob("port-*"):
        helper = _forwarder(file)
        if file.name not in wanted or not helper:
            if helper:
                _end(helper)
            file.unlink()
    for key, entry in wanted.items():
        if (folder / key).exists():
            continue
        command = [sys.executable, "-I", str(HERE / "forward.py"), str(process), str(entry["box"]), str(entry["computer"])]
        podman.show_command(command, "runs until the box stops")
        helper = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            start_new_session=True, cwd="/",
        )
        if helper.stdout.readline().strip() == "ready":
            write_file(folder / key, str(helper.pid))
        else:
            reason = (helper.stderr.read().strip().splitlines() or ["unknown reason"])[-1]
            problems.append(f"Port {entry['computer']} couldn't be opened: {reason}.")
        helper.stdout.close()
        helper.stderr.close()
        helper.returncode = 0  # it lives on without us
    return problems


def add_folder(name: str, path: Path, readonly: bool) -> str:
    real = folders.check_folder(path)
    access = "read" if readonly else "write"

    def edit(document):
        for entry in document.get("folders", []):
            if expand(entry["path"]) == real:
                if entry.get("access", "write") == access:
                    raise BoxError(f"{short(real)} is already in the box.")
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
        raise BoxError(f"{short(Path(os.path.abspath(path.expanduser())))} isn't in this box. See its folders with: box {name}")
    settings.change(name, lambda document: settings.remove_entry(document, "folders", matches))
    return short(sorted(wanted)[0])


def add_port(name: str, port: int) -> int:
    values = settings.load(name)
    for entry in values["ports"]:
        if entry["box"] == port:
            raise BoxError(f"Port {port} is already open at http://localhost:{entry['computer']}")
    taken = ports_in_use() | {values["t3"]["port"]}
    computer = free_port(max(port, 1024), taken)
    settings.change(name, lambda document: settings.add_entry(document, "ports", {"box": port, "computer": computer}))
    return computer


def remove_port(name: str, port: int) -> None:
    if not any(entry["box"] == port for entry in settings.load(name)["ports"]):
        raise BoxError(f"Port {port} isn't open in this box.")
    settings.change(name, lambda document: settings.remove_entry(document, "ports", lambda e: e["box"] == port))


def set_option(name: str, option: str, value) -> None:
    settings.change(name, lambda document: settings.set_option(document, option, value))


# ---------------------------------------------------------------- tools

def install_tool(name: str, packages: list[str], scripts: list[str], confirm, save) -> bool:
    """Install into the container, running or not. `confirm` gets the size, `save` changes the settings."""
    with lock(name):
        values = settings.load(name)
        started = not is_open(name, podman.inspect(name))
        extra = tools.sites(values)
        try:
            if started:
                _stop(name)
                prepare(name, values)
            more = [site for key in scripts for site in templates.load(key).sites]
            tools.set_network(name, values["network"], [*tools.DEBIAN, *extra, *more])
            if packages and not confirm(tools.package_size(name, packages)):
                return False
            what = {"packages": packages, "scripts": scripts}
            tools.install(name, what, values)
            save()
            _installed(name, what)
        finally:
            if started:
                _stop(name)
            else:
                tools.set_network(name, values["network"], extra)
    return True


def add_package(name: str, package: str, confirm) -> bool:
    if not templates.PACKAGE.fullmatch(package):
        raise BoxError(f"“{package}” isn't a Debian package name. For example: gnuplot")
    if package in settings.load(name)["tools"]["apt"]:
        raise BoxError(f"{package} is already installed in {name}.")
    return install_tool(name, [package], [], confirm, lambda: _change_tools(name, "apt", add=package))


def add_template(name: str, key: str, confirm, place: str = "") -> bool:
    template = templates.load(key)
    if key in settings.load(name)["tools"]["templates"]:
        raise BoxError(f"{template.name} is already in {name}.")

    def save():
        if place:
            settings.change(name, lambda document: settings.set_option(document, f"tools.folders.{key}", place))
        _change_tools(name, "templates", add=key)

    scripts = [key] if template.script and not template.shared else []
    if not template.packages and not scripts:
        save()
        return True
    return install_tool(name, template.packages, scripts, confirm, save)


def remove_tool(name: str, kind: str, item: str) -> None:
    if item not in settings.load(name)["tools"][kind]:
        raise BoxError(f"{item} isn't installed in {name}. See its tools with: box {name}")
    _change_tools(name, kind, remove=item)


def _change_tools(name: str, kind: str, add: str = "", remove: str = "") -> None:
    items = [item for item in settings.load(name)["tools"][kind] if item != remove] + ([add] if add else [])
    settings.change(name, lambda document: settings.set_option(document, f"tools.{kind}", items))


# ---------------------------------------------------------------- stopping and deleting

def _stop(name: str) -> None:
    info = podman.inspect(name)
    if info and info["State"]["Running"]:
        run("podman", "stop", "--time", "10", container(name), check="The box couldn't be stopped.")
    for file in (RUNTIME / name).glob("*"):
        if file.name.startswith("port-") and (helper := _forwarder(file)):
            _end(helper)
        file.unlink()


def stop(name: str) -> bool:
    must_exist(name)
    with lock(name):
        info = podman.inspect(name)
        _stop(name)
        return bool(info and info["State"]["Running"])


def branches(name: str, remove: list[str] = (), merged: bool = False) -> dict:
    """The agents' branches and working copies, in a running box. Removes the working copies that are
    named, or with `merged` all merged ones, unless something in them would be lost."""
    values = settings.load_working(name)
    request = {
        "copies": str(t3_data(name) / "worktrees"), "database": str(t3_data(name) / "userdata/statev2.sqlite"),
        "projects": [folder["path"] for folder in values.folders if not folder["readonly"]],
        "email": agent(name, values)[1], "remove": list(remove), "merged": merged,
    }
    result = execute(name, "python3", "-I", "-", json.dumps(request), stdin=(HERE / "worktrees.py").read_text(),
                     note="with box's worktrees.py", check="Git didn't answer.", timeout=300)
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise BoxError("The agents' branches couldn't be checked.") from None


def clean(name: str, remove: list[str] = ()) -> dict:
    """Remove merged working copies, or the ones that are named. Starts the box for it if needed, without T3."""
    must_exist(name)
    with lock(name):
        started = not is_open(name, podman.inspect(name))
        try:
            if started:
                _stop(name)
                prepare(name, settings.load_working(name))
            return branches(name, remove, merged=not remove)
        finally:
            if started:
                _stop(name)


def unfinished_work(name: str) -> list[dict] | None:
    """T3's working copies with work that isn't merged or committed. None if it couldn't be checked."""
    with lock(name):
        info, started = podman.inspect(name), False
        try:
            if not (t3_data(name) / "worktrees").is_dir():
                return []
            if not (info and info["State"]["Running"]):
                started = True
                prepare(name, settings.load_working(name))
            return [copy for copy in branches(name)["left"] if copy["path"] and (copy["unsaved"] or not copy["merged"])]
        except BoxError:
            return None
        finally:
            if started:
                _stop(name)


def delete(name: str) -> None:
    """Remove the container and the box's own data. Project folders are never touched."""
    must_exist(name)
    data = box_data(name)
    with lock(name):
        _stop(name)
        if podman.inspect(name):
            run("podman", "rm", container(name), check="The container couldn't be removed.")
        for half in (f"{name}.old", f"{name}.new"):  # left by an interrupted update
            if run("podman", "container", "exists", container(half)).returncode == 0:
                run("podman", "rm", "--force", "--time", "0", container(half), check="An old container couldn't be removed.")
        # The real project folders are mounted below this folder. Nothing is deleted while one is left.
        left = podman.in_podman(HERE / "mounts.py", {"clear": str(data)})
        points = [line.split()[4] for line in Path("/proc/self/mountinfo").read_text().splitlines()]
        left += [point for point in points if (point + "/").startswith(f"{data}/")]
        if left:
            raise BoxError(
                "Nothing was deleted, because these folders are still connected:\n  " + "\n  ".join(left)
                + "\n  Restart the computer and delete the box again."
            )
        if data.is_symlink() or data.parent != DATA / "boxes":
            raise BoxError(f"Nothing was deleted, because {short(data)} isn't an ordinary folder.")
        if data.exists():
            # A fresh namespace that starts from the computer's normal view, where no project is mounted
            # below this folder. Never do this inside `podman unshare`.
            run("unshare", "--user", "--map-auto", "--map-root-user", "--mount",
                "rm", "-rf", "--one-file-system", "--", data, timeout=600,
                check="The box's data couldn't be removed completely. Delete the box again.")
        tools.remove_gradle_folder(name)
        settings_file(name).unlink()
        show(f"# delete {short(settings_file(name))}")
