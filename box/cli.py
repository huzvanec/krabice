"""The commands. They only read what was typed, and call the functions in boxes.py."""

import difflib
import os
import shlex
import signal
import subprocess
import sys
import webbrowser
from pathlib import Path

from box import boxes, folders, podman, setup, settings, templates, tools
from box.common import RESERVED, BoxError, check_name, settings_file, short
from box.sites import covers, parse_site

HELP = """\
box gives each project its own locked-down container with T3 Code inside.

  box list                              all boxes
  box new [name] [folder]               create a box, asks for what is missing
  box setup                             check this computer and prepare the first box
  box help

For a box that exists, its name comes first:

  box touchpad                          status and settings
  box touchpad open [--sign-in]         start the box and open T3 in the browser
  box touchpad stop
  box touchpad shell                    administrator shell inside the box
  box touchpad edit                     open the settings file in $EDITOR
  box touchpad delete
  box touchpad folder add ~/code/docs [--read-only]
  box touchpad folder remove ~/code/docs
  box touchpad install|remove template latex
  box touchpad install|remove apt gnuplot
  box touchpad port add|remove 5173     open a web server of the box at localhost
  box touchpad net mode selected|internet|everything
  box touchpad net whitelist|blacklist add|remove github.com

Add --yes to answer every question with yes. Dim lines starting with $ are the commands
box runs on this computer. Dim lines starting with # are files and folders it changes."""

LATER = {"update", "clean", "idle"}


class Input:
    """The typed words, without the options."""

    def __init__(self, words: list[str]):
        self.options = {word for word in words if word.startswith("--")}
        self.words = [word for word in words if not word.startswith("--")]
        self.used: set[str] = set()

    def option(self, name: str) -> bool:
        self.used.add(name)
        return name in self.options

    def take(self, usage: str) -> str:
        if not self.words:
            raise BoxError(f"Something is missing. Use it like this: box {usage}")
        return self.words.pop(0)

    def done(self, usage: str) -> None:
        extra = [*self.words, *sorted(self.options - self.used - {"--yes"})]
        if extra:
            raise BoxError(f"“{extra[0]}” wasn't expected here. Use it like this: box {usage}")


def ask(question: str, default: str, given: Input) -> str:
    if "--yes" in given.options or not sys.stdin.isatty():
        return default
    return input(f"{question} [{default}]: ").strip() or default


def confirm(question: str, given: Input) -> bool:
    if "--yes" in given.options:
        return True
    if not sys.stdin.isatty():
        raise BoxError(f"{question} Nothing was changed. Add --yes to agree.")
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def warn(problems: list[str]) -> None:
    for problem in problems:
        print(f"Note: {problem}")


def size(number: int | None) -> str:
    if number is None:
        return "-"
    return f"{number / 1e9:.1f} GB" if number >= 1e9 else f"{number / 1e6:.0f} MB"


# ---------------------------------------------------------------- commands without a box

def command_list(given: Input) -> None:
    given.done("list")
    rows = boxes.overview()
    if not rows:
        print("There are no boxes yet. Create the first one with: box new")
        return
    table = [("Box", "Status", "Memory", "Disk", "Address")]
    table += [(r["name"], r["status"], size(r["memory"]), size(r["disk"]), r["address"]) for r in rows]
    widths = [max(len(row[column]) for row in table) for column in range(5)]
    for row in table:
        print("  ".join(text.ljust(width) for text, width in zip(row, widths)).rstrip())


def ready() -> None:
    if found := setup.problems():
        raise BoxError("This computer isn't ready yet:\n\n" + "\n\n".join(found))


def command_setup(given: Input) -> None:
    given.done("setup")
    ready()
    podman.base_image()
    for key in templates.keys():
        template = templates.load(key)
        if not template.login:
            continue
        signed_in = template.secret.exists()
        question = f"{template.name} is signed in. Sign in again?" if signed_in else f"Do you want to use {template.name}?"
        if sys.stdin.isatty() and "--yes" not in given.options and confirm(question, given):
            tools.sign_in(template)
            print(f"{template.name} is signed in for all boxes that use it.")
    print("Everything is ready. Create a box with: box new")


def allow_folder(path: Path, given: Input) -> None:
    real = folders.check_folder(path)
    if folders.starts_programs(real) and not confirm(
        f"Files in {short(real)} can start programs on your computer, so a mistake there reaches outside "
        "the box. Add it anyway?", given
    ):
        raise BoxError("Nothing was changed.")


def allow_template(template: templates.Template, given: Input) -> str:
    """Ask what a template needs from the owner. Returns the folder it uses, if any."""
    if template.agree and not template.shared_folder.exists():
        if not confirm(f"{template.agree}\nDo you accept it?", given):
            raise BoxError("Nothing was changed.")
        tools.fill(template, agreed=True)
    if not template.folder:
        return ""
    place = ask(f"Folder for {template.name}", templates.find_folder(template) or "none", given)
    if place == "none":
        raise BoxError(template.folder.get("help", "This template needs a folder."))
    return short(folders.check_folder(Path(place), system_too=True))


def command_new(given: Input) -> None:
    usage = "new [name] [folder]"
    here = Path.cwd().resolve()
    name = given.words.pop(0) if given.words else ""
    folder = given.words.pop(0) if given.words else ""
    given.done(usage)
    ready()
    if not name:
        suggestion = "".join(letter if letter.isalnum() and letter.isascii() else "-" for letter in here.name.lower())
        suggestion = suggestion.strip("-0123456789")[:40].strip("-") or "project"
        name = ask("Name of the box", suggestion, given)
    check_name(name)
    if name in settings.names():
        raise BoxError(f"The box “{name}” exists already. Open it with: box {name} open")
    if not folder:
        try:
            suggestion = short(folders.check_folder(here))
        except BoxError:
            suggestion = "none"
        folder = ask("Project folder, or none", suggestion, given)
    path = None if folder == "none" else Path(folder)
    if path:
        allow_folder(path, given)
    usual = settings.defaults()
    signed_in = [key for key in templates.keys() if (t := templates.load(key)).login and t.secret.exists()]
    print("Templates: " + ", ".join(templates.keys())) if sys.stdin.isatty() else None
    typed = ask("Templates, separated by spaces, or none",
                " ".join(usual["tools"]["templates"] or signed_in) or "none", given)
    chosen = [] if typed == "none" else list(dict.fromkeys(typed.replace(",", " ").split()))
    places = {key: place for key in chosen if (place := allow_template(templates.load(key), given))}
    mode = ask("Network: selected, internet or everything", usual["network"]["mode"], given)
    idle = ask(f"Stop when idle for ({', '.join(settings.IDLE)})", usual["idle"], given)
    git_name = ask("The agent's name in Git", usual["git"]["name"] or f"{name} agent", given)
    git_email = ask("The agent's email in Git", usual["git"]["email"] or f"agent@{name}.invalid", given)
    boxes.create(name, path, mode, idle, git_name, git_email, chosen, places)
    print(f"The box “{name}” is ready. Open it with: box {name} open")


# ---------------------------------------------------------------- commands for one box

def show_box(name: str, given: Input) -> None:
    given.done(name)
    values = settings.load_working(name)
    row = next(row for row in boxes.overview() if row["name"] == name)
    print(f"{name}: {row['status']}, {size(row['disk'])} on disk" + (f", {row['address']}" if row["address"] else ""))
    print(f"  Network  {values['network']['mode']}")
    for option, label in (("whitelist", "Allowed"), ("blacklist", "Blocked")):
        if values["network"][option]:
            print(f"  {label}  {', '.join(values['network'][option])}")
    for folder in values.folders:
        print(f"  Folder   {short(folder['path'])}  {'read-only' if folder['readonly'] else 'writable'}")
    for kind, label in (("templates", "Tools"), ("apt", "Debian")):
        if values["tools"][kind]:
            print(f"  {label:8} {', '.join(values['tools'][kind])}")
    for port in values["ports"]:
        print(f"  Port     {port['box']} in the box is http://localhost:{port['computer']}")
    print(f"  Settings {short(settings_file(name))}")


def open_box(name: str, given: Input) -> None:
    sign_in = given.option("--sign-in")
    given.done(f"{name} open [--sign-in]")
    link, problems = boxes.open_box(name, sign_in)
    warn(problems)
    has_screen = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    if has_screen and webbrowser.open(link):
        print(f"T3 is open in your browser: {link.partition('/pair')[0]}")
    else:
        print(f"Open this address in your browser: {link}")


def stop_box(name: str, given: Input) -> None:
    given.done(f"{name} stop")
    info = podman.inspect(name)
    if info and info["State"]["Running"]:
        agents = boxes.busy_agents(name)
        if agents and not confirm(f"{agents} agent{'s are' if agents > 1 else ' is'} working or waiting for you in {name}. Stop anyway?", given):
            return
    print(f"{name} is stopped." if boxes.stop(name) else f"{name} wasn't running.")


def shell(name: str, given: Input) -> None:
    given.done(f"{name} shell")
    if not boxes.is_open(name, podman.inspect(name)):
        raise BoxError(f"{name} isn't running. Start it first with: box {name} open")
    print("You are the administrator of this box. Leave with: exit", flush=True)
    command = [
        "podman", "exec", "--interactive", *(["--tty"] if sys.stdin.isatty() else []),
        "--user", "0", "--privileged", "--env", "HOME=/root", "--workdir", "/root", podman.container(name),
        *podman.REDUCED_RIGHTS, "bash",
    ]
    podman.show_command(command)
    subprocess.run(command)


def edit(name: str, given: Input) -> None:
    given.done(f"{name} edit")
    command = [*shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"), str(settings_file(name))]
    podman.show_command(command)
    try:
        subprocess.run(command)
    except FileNotFoundError:
        raise BoxError(f"The editor “{command[0]}” isn't installed. Set another one in EDITOR.") from None
    warn(boxes.sync(name))
    print("The settings are fine.")


def delete(name: str, given: Input) -> None:
    given.done(f"{name} delete")
    work = boxes.unfinished_work(name)
    if work is None:
        print("box couldn't check whether agents left unfinished work in this box.")
    for copy in work or []:
        print(f"  {short(copy['project'])}, {copy['branch']}: " + " and ".join(
            text for text, true in (("changes that aren't committed will be lost", copy["unsaved"]),
                                    ("not merged, the branch stays in your project", not copy["merged"])) if true))
    if not confirm(f"Delete the box “{name}” with its conversations and settings? Your project folders stay.", given):
        print("Nothing was deleted.")
        return
    boxes.delete(name)
    print(f"{name} is deleted. Your project folders are untouched.")


def folder(name: str, given: Input) -> None:
    usage = f"{name} folder add|remove <folder> [--read-only]"
    action, path = given.take(usage), Path(given.take(usage))
    readonly = given.option("--read-only")
    given.done(usage)
    if action == "add":
        if not readonly:
            allow_folder(path, given)
        shown = boxes.add_folder(name, path, readonly)
        warn(boxes.sync(name))
        print(f"{shown} is now in {name}, {'read-only' if readonly else 'writable'}.")
    elif action == "remove":
        shown = boxes.remove_folder(name, path)
        warn(boxes.sync(name))
        print(f"{shown} is no longer in {name}. A program that was already using it may keep it open until it ends.")
    else:
        raise BoxError(f"Use it like this: box {usage}")


def port(name: str, given: Input) -> None:
    usage = f"{name} port add|remove <number>"
    action, typed = given.take(usage), given.take(usage)
    given.done(usage)
    if not typed.isdecimal() or not 1 <= int(typed) <= 65535:
        raise BoxError(f"“{typed}” isn't a port. Use a number from 1 to 65535, for example 5173.")
    if action == "add":
        computer = boxes.add_port(name, int(typed))
        warn(boxes.sync(name))
        print(f"While {name} runs, its port {typed} is at http://localhost:{computer}")
    elif action == "remove":
        boxes.remove_port(name, int(typed))
        warn(boxes.sync(name))
        print(f"Port {typed} is closed.")
    else:
        raise BoxError(f"Use it like this: box {usage}")


def net(name: str, given: Input) -> None:
    usage = f"{name} net mode <mode>, or: box {name} net whitelist|blacklist add|remove <site>"
    what = given.take(usage)
    if what == "mode":
        mode = given.take(f"{name} net mode {'|'.join(settings.MODES)}")
        given.done(usage)
        settings.change(name, lambda document: settings.set_option(document, "network.mode", mode))
        warn(boxes.sync(name))
        print(f"{name} now uses the network mode “{mode}”.")
        return
    action = given.take(usage)
    if what not in ("whitelist", "blacklist") or action not in ("add", "remove"):
        raise BoxError(f"Use it like this: box {usage}")
    site, note = parse_site(given.take(usage))
    given.done(usage)
    if note:
        print(note)
    network = settings.load(name)["network"]
    entries = list(network[what])
    if action == "add":
        for entry in entries:
            if covers(entry, site):
                raise BoxError(f"{site} is already in the {what}" + ("." if entry == site else f", because {entry} covers it."))
        entries.append(site)
    elif site not in entries:
        raise BoxError(f"{site} isn't in the {what}.")
    else:
        entries.remove(site)
    settings.change(name, lambda document: settings.set_option(document, f"network.{what}", entries))
    warn(boxes.sync(name))
    print(f"{site} is {'now' if action == 'add' else 'no longer'} in the {what} of {name}.")
    if what == "whitelist" and action == "add":
        if network["mode"] != "selected":
            print(f"It has no effect in the mode “{network['mode']}”. Only “selected” uses the whitelist.")
        if any(covers(entry, site) for entry in network["blacklist"]):
            print("The blacklist blocks it, and the blacklist always wins.")


def install(name: str, given: Input) -> None:
    usage = f"{name} install template|apt <name>"
    kind, what = given.take(usage), given.take(usage)
    given.done(usage)
    if kind == "apt":
        done = boxes.add_package(name, what, lambda size: confirm(f"{what} needs {size}. Install it?", given))
    elif kind == "template":
        template = templates.load(what)
        place = allow_template(template, given)
        if template.script and not template.shared:
            print(template.script_text)
            if not confirm("This script runs as administrator inside the box, which can see its folders and logins. "
                           "Run it?", given):
                raise BoxError("Nothing was changed.")
        done = boxes.add_template(name, what, lambda size: confirm(f"{template.name} needs {size}. Install it?", given), place)
        what = template.name
    else:
        raise BoxError(f"Use it like this: box {usage}")
    if not done:
        print("Nothing was installed.")
        return
    warn(boxes.sync(name))
    print(f"{what} is installed in {name}.")


def remove(name: str, given: Input) -> None:
    usage = f"{name} remove template|apt <name>"
    kind, what = given.take(usage), given.take(usage)
    given.done(usage)
    if kind not in ("template", "apt"):
        raise BoxError(f"Use it like this: box {usage}")
    boxes.remove_tool(name, "templates" if kind == "template" else "apt", what)
    warn(boxes.sync(name))
    print(f"{what} is removed from the settings of {name}. The next open makes a new container without it.")


ACTIONS = {
    "install": install, "remove": remove,
    "open": open_box, "stop": stop_box, "shell": shell, "edit": edit, "delete": delete,
    "folder": folder, "port": port, "net": net,
}


def closest(word: str, choices) -> str:
    found = difflib.get_close_matches(word, choices, 1, 0.5)
    return f" Did you mean “{found[0]}”?" if found else ""


def dispatch(words: list[str]) -> None:
    if any(word in ("--help", "-h") for word in words) or words[:1] == ["help"]:
        print(HELP)
        return
    given = Input(words)
    if not given.words:
        command_list(given)  # the screen comes later
        return
    first = given.words.pop(0)
    if first in LATER and first in RESERVED:
        raise BoxError(f"“box {first}” isn't built yet. It comes in a later round.")
    if first in RESERVED:
        if first == "list":
            warn(boxes.sync_all())
        {"list": command_list, "new": command_new, "setup": command_setup}[first](given)
        return
    names = settings.names()
    if first not in names:
        if first in ACTIONS and given.words and given.words[0] in names:
            raise BoxError(f"The box's name comes first: box {given.words[0]} {first}")
        raise BoxError(f"There is no box called “{first}”.{closest(first, [*names, *RESERVED])} See all boxes with: box list")
    if not given.words:
        warn(boxes.sync_all())
        show_box(first, given)
        return
    action = given.words.pop(0)
    if action in LATER:
        raise BoxError(f"“{action}” isn't built yet. It comes in a later round.")
    if action not in ACTIONS:
        raise BoxError(f"A box can't do “{action}”.{closest(action, ACTIONS)} See all commands with: box help")
    if action != "delete":
        warn(boxes.sync_all())
    ACTIONS[action](first, given)


def _interrupted(*_):
    raise KeyboardInterrupt


def main() -> int:
    # A closed terminal or "kill" should also tidy up half-finished work.
    for number in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(number, _interrupted)
    try:
        dispatch(sys.argv[1:])
        return 0
    except BoxError as error:
        print(error, file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 130
