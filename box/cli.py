"""The commands. They only read what was typed, and call the functions in boxes.py."""

import difflib
import os
import shlex
import signal
import subprocess
import sys
import webbrowser
from pathlib import Path

from box import boxes, folders, podman, setup, settings, templates, tools, update
from box.common import RESERVED, BoxError, check_name, settings_file, short
from box.pick import pick
from box.sites import covers, parse_site

HELP = """\
box gives each project its own locked-down container with T3 Code inside.

  box                                   the screen with all boxes
  box list                              all boxes, printed here
  box new [name] [folder]               create a box, asks for what is missing
  box update [--keep-old]               new versions for all boxes
  box setup                             check this computer, prepare the first box, sign in agents
  box help

For a box that exists, its name comes first:

  box touchpad                          the screen for this box
  box touchpad open [--sign-in]         start the box and open T3 in the browser
  box touchpad stop
  box touchpad shell                    administrator shell inside the box
  box touchpad edit                     open the settings file in $EDITOR
  box touchpad delete
  box touchpad clean                    remove working copies that are merged
  box touchpad idle never|10m|30m|1h|2h|3h|12h
  box touchpad folder add ~/code/docs [--read-only]
  box touchpad folder remove ~/code/docs
  box touchpad install|remove template latex
  box touchpad install|remove apt gnuplot
  box touchpad port add|remove 5173     open a web server of the box at localhost
  box touchpad net mode selected|internet|everything
  box touchpad net whitelist|blacklist add|remove github.com

Add --yes to answer every question with yes. Dim lines starting with $ are the commands
box runs on this computer. Dim lines starting with # are files and folders it changes."""


class Input:
    """The typed words, without the options."""

    def __init__(self, words: list[str]):
        self.options = {word for word in words if word.startswith("--")}
        self.words = [word for word in words if not word.startswith("--")]
        self.used: set[str] = set()

    def with_words(self, words: list[str]) -> "Input":
        """Read other words, and keep talking to the owner in the same way."""
        Input.__init__(self, words)
        return self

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

    # How a command talks to the owner. The screen replaces these.

    @property
    def interactive(self) -> bool:
        return "--yes" not in self.options and sys.stdin.isatty() and sys.stdout.isatty()

    def tell(self, text: str) -> None:
        print(text, flush=True)

    def warn(self, problems: list[str]) -> None:
        for problem in problems:
            self.tell(f"Note: {problem}")

    def ask(self, question: str, default: str) -> str:
        return (input(f"{question} [{default}]: ").strip() or default) if self.interactive else default

    def confirm(self, question: str) -> bool:
        if "--yes" in self.options:
            return True
        if not self.interactive:
            raise BoxError(f"{question} Nothing was changed. Add --yes to agree.")
        return pick(question, ["No", "Yes"]) == 1

    def sign_in(self, template: templates.Template) -> None:
        tools.sign_in(template)

    def visit(self, name: str, link: str) -> None:
        """Show a page in the browser. The link can hold a one-time sign-in."""
        if not browse(link):
            self.tell(f"Open this address in your browser: {link}")
        else:
            self.tell(f"T3 is open in your browser: {link.partition('/pair')[0]}")


def browse(link: str) -> bool:
    return bool((os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and webbrowser.open(link))


def size(number: int | None) -> str:
    if number is None:
        return "-"
    return f"{number / 1e9:.1f} GB" if number >= 1e9 else f"{number / 1e6:.0f} MB"


# ---------------------------------------------------------------- commands without a box

def command_list(given: Input) -> None:
    given.done("list")
    rows = boxes.overview()
    if not rows:
        given.tell("There are no boxes yet. Create the first one with: box new")
        return
    table = [("Box", "Status", "Memory", "Disk", "Address")]
    table += [(r["name"], r["status"], size(r["memory"]), size(r["disk"]), r["address"]) for r in rows]
    widths = [max(len(row[column]) for row in table) for column in range(5)]
    for row in table:
        given.tell("  ".join(text.ljust(width) for text, width in zip(row, widths)).rstrip())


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
        if given.interactive and given.confirm(question):
            given.sign_in(template)
            given.tell(f"{template.name} is signed in for all boxes that use it.")
    if not settings.names() and given.interactive and given.confirm("Everything is ready. Create your first box now?"):
        command_new(given)
    else:
        given.tell("Everything is ready. Create a box with: box new")


def allow_folder(path: Path, given: Input) -> None:
    real = folders.check_folder(path)
    if folders.starts_programs(real) and not given.confirm(
        f"Files in {short(real)} can start programs on your computer, so a mistake there reaches outside "
        "the box. Add it anyway?"):
        raise BoxError("Nothing was changed.")


def allow_template(template: templates.Template, given: Input) -> str:
    """Ask what a template needs from the owner. Returns the folder it uses, if any."""
    if template.agree and not template.shared_folder.exists():
        if not given.confirm(f"{template.agree}\nDo you accept it?"):
            raise BoxError("Nothing was changed.")
        tools.fill(template, agreed=True)
    if not template.folder:
        return ""
    place = given.ask(f"Folder for {template.name}", templates.find_folder(template) or "none")
    if place == "none":
        raise BoxError(template.folder.get("help", "This template needs a folder."))
    return short(folders.check_folder(Path(place), system_too=True))


def proposal(name: str = "", folder: str = "") -> dict:
    """Sensible answers to all questions about a new box."""
    if not folder:
        try:
            folder = short(folders.check_folder(Path.cwd()))
        except BoxError:
            folder = "none"
    usual = settings.defaults()
    ready_to_use = [key for key in templates.keys() if (t := templates.load(key)).login and t.secret.exists()]
    return {
        "folder": folder, "name": name or suggest_name(folder), "templates": usual["tools"]["templates"] or ready_to_use,
        "mode": usual["network"]["mode"], "idle": usual["idle"],
        "git_name": usual["git"]["name"], "git_email": usual["git"]["email"],
    }


def suggest_name(folder: str) -> str:
    typed = "" if folder == "none" else Path(folder).expanduser().resolve().name.lower()
    base = "".join(letter if letter.isalnum() and letter.isascii() else "-" for letter in typed)
    base = base.strip("-0123456789")[:36].strip("-") or "project"
    taken, number, name = {*settings.names(), *RESERVED}, 1, base
    while name in taken:
        number += 1
        name = f"{base}-{number}"
    return name


def new_name(name: str) -> str:
    check_name(name)
    if name in settings.names():
        raise BoxError(f"The box “{name}” exists already. Open it with: box {name} open")
    return name


def command_new(given: Input) -> None:
    name = given.words.pop(0) if given.words else ""
    folder = given.words.pop(0) if given.words else ""
    given.done("new [name] [folder]")
    ready()
    if name:
        new_name(name)
    answers = proposal(name, folder)
    if given.interactive:
        from box import screen  # Textual takes a moment to load, and other commands don't need it
        answers = screen.ask_for_box(answers)
        if not answers:
            raise KeyboardInterrupt
    create(answers, given)


def create(answers: dict, given: Input) -> None:
    name, path = new_name(answers["name"]), None
    if answers["folder"] != "none":
        path = Path(answers["folder"]).expanduser()
        allow_folder(path, given)
    chosen = [templates.load(key) for key in answers["templates"]]
    places = {template.key: place for template in chosen if (place := allow_template(template, given))}
    boxes.create(name, path, answers["mode"], answers["idle"], answers["git_name"] or f"{name} agent",
                 answers["git_email"] or f"agent@{name}.invalid", answers["templates"], places)
    for template in chosen:
        if template.login and not template.secret.exists():
            if given.interactive and given.confirm(f"{template.name} isn't signed in. Sign in now, once for all boxes?"):
                given.sign_in(template)
            else:
                given.tell(f"{template.name} isn't signed in yet. Sign in with: box setup")
    if answers["idle"] != "never":
        given.tell(f"It stops by itself after {answers['idle']} without use. Change that with: box {name} idle <time>")
    given.tell(f"The box “{name}” is ready. Open it with: box {name} open")


def command_update(given: Input) -> None:
    keep_old = given.option("--keep-old")
    given.done("update [--keep-old]")
    ready()
    running = [row for row in boxes.overview(disk=False) if row["kind"] not in ("stopped", "problem")]
    busy = [row["name"] for row in running if row["kind"] == "busy"]
    if busy and not given.confirm(f"Agents are working or waiting for you in {', '.join(busy)}. The update stops them. Update anyway?"):
        return
    if running and not busy and not given.confirm(
            f"{', '.join(row['name'] for row in running)}: each running box restarts once. Update now?"):
        return
    if not update.update(given.tell, keep_old):
        raise BoxError("Not everything was updated. Nothing is lost, and you can run it again with: box update")
    given.tell("Everything is up to date.")


# ---------------------------------------------------------------- commands for one box

def show_box(name: str, given: Input) -> None:
    given.done(name)
    values = settings.load_working(name)
    row = next(row for row in boxes.overview() if row["name"] == name)
    given.tell(f"{name}: {row['status']}, {size(row['disk'])} on disk" + (f", {row['address']}" if row["address"] else ""))
    given.tell(f"  Network  {values['network']['mode']}")
    for option, label in (("whitelist", "Allowed"), ("blacklist", "Blocked")):
        if values["network"][option]:
            given.tell(f"  {label}  {', '.join(values['network'][option])}")
    for folder in values.folders:
        given.tell(f"  Folder   {short(folder['path'])}  {'read-only' if folder['readonly'] else 'writable'}")
    for kind, label in (("templates", "Tools"), ("apt", "Debian")):
        if values["tools"][kind]:
            given.tell(f"  {label:8} {', '.join(values['tools'][kind])}")
    for port in values["ports"]:
        given.tell(f"  Port     {port['box']} in the box is http://localhost:{port['computer']}")
    given.tell(f"  Settings {short(settings_file(name))}")


def open_box(name: str, given: Input) -> None:
    sign_in = given.option("--sign-in")
    given.done(f"{name} open [--sign-in]")
    link, problems = boxes.open_box(name, sign_in)
    given.warn(problems)
    given.visit(name, link)


def stop_box(name: str, given: Input) -> None:
    given.done(f"{name} stop")
    info = podman.inspect(name)
    if info and info["State"]["Running"]:
        agents = boxes.busy_agents(name)
        if agents and not given.confirm(f"{agents} agent{'s are' if agents > 1 else ' is'} working or waiting for you in {name}. Stop anyway?"):
            return
    given.tell(f"{name} is stopped." if boxes.stop(name) else f"{name} wasn't running.")


def shell(name: str, given: Input) -> None:
    given.done(f"{name} shell")
    if not boxes.is_open(name, podman.inspect(name)):
        raise BoxError(f"{name} isn't running. Start it first with: box {name} open")
    given.tell("You are the administrator of this box. Leave with: exit")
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
    given.warn(boxes.sync(name))
    given.tell("The settings are fine.")


def delete(name: str, given: Input) -> None:
    given.done(f"{name} delete")
    work = boxes.unfinished_work(name)
    if work is None:
        given.tell("box couldn't check whether agents left unfinished work in this box.")
    for copy in work or []:
        given.tell(f"  {short(copy['project'])}, {copy['branch']}: " + " and ".join(
            text for text, true in (("changes that aren't committed will be lost", copy["unsaved"]),
                                    ("not merged, the branch stays in your project", not copy["merged"])) if true))
    if not given.confirm(f"Delete the box “{name}” with its conversations and settings? Your project folders stay."):
        given.tell("Nothing was deleted.")
        return
    boxes.delete(name)
    given.tell(f"{name} is deleted. Your project folders are untouched.")


def clean(name: str, given: Input) -> None:
    given.done(f"{name} clean")
    result = boxes.clean(name)
    copies = [copy for copy in result["left"] if copy["path"]]
    for copy in result["removed"]:
        given.tell(f"Removed the working copy of {copy['branch'] or 'a merged commit'}, which is merged. T3 makes it again if you need it.")
    for copy in copies:
        reason = ("an agent uses it" if copy["busy"] else "it has changes that aren't committed" if copy["unsaved"]
                  else f"{copy['commits']} commit(s) aren't merged")
        given.tell(f"Kept the working copy of {copy['branch'] or 'a single commit'}: {reason}.")
    if not result["removed"] and not copies:
        given.tell("There is nothing to clean up.")
    # Only copies whose work stays safe on a branch can go, and never because of --yes.
    spare = [copy for copy in copies if copy["branch"] and not copy["busy"] and not copy["unsaved"]]
    for copy in spare if given.interactive else []:
        if given.confirm(f"Remove the working copy of {copy['branch']} anyway? Its commits stay on the branch."):
            boxes.clean(name, [copy["path"]])
            given.tell(f"Removed the working copy of {copy['branch']}.")


def idle(name: str, given: Input) -> None:
    usage = f"{name} idle {'|'.join(settings.IDLE)}"
    time = given.take(usage)
    given.done(usage)
    boxes.set_option(name, "idle", time)
    given.warn(boxes.sync(name))
    given.tell(f"{name} never stops by itself now." if time == "never" else f"{name} now stops after {time} without use.")


def folder(name: str, given: Input) -> None:
    usage = f"{name} folder add|remove <folder> [--read-only]"
    action, path = given.take(usage), Path(given.take(usage))
    readonly = given.option("--read-only")
    given.done(usage)
    if action == "add":
        if not readonly:
            allow_folder(path, given)
        shown = boxes.add_folder(name, path, readonly)
        given.warn(boxes.sync(name))
        given.tell(f"{shown} is now in {name}, {'read-only' if readonly else 'writable'}.")
    elif action == "remove":
        shown = boxes.remove_folder(name, path)
        given.warn(boxes.sync(name))
        given.tell(f"{shown} is no longer in {name}. A program that was already using it may keep it open until it ends.")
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
        given.warn(boxes.sync(name))
        given.tell(f"While {name} runs, its port {typed} is at http://localhost:{computer}")
    elif action == "remove":
        boxes.remove_port(name, int(typed))
        given.warn(boxes.sync(name))
        given.tell(f"Port {typed} is closed.")
    else:
        raise BoxError(f"Use it like this: box {usage}")


def net(name: str, given: Input) -> None:
    usage = f"{name} net mode <mode>, or: box {name} net whitelist|blacklist add|remove <site>"
    what = given.take(usage)
    if what == "mode":
        mode = given.take(f"{name} net mode {'|'.join(settings.MODES)}")
        given.done(usage)
        boxes.set_option(name, "network.mode", mode)
        given.warn(boxes.sync(name))
        given.tell(f"{name} now uses the network mode “{mode}”.")
        return
    action = given.take(usage)
    if what not in ("whitelist", "blacklist") or action not in ("add", "remove"):
        raise BoxError(f"Use it like this: box {usage}")
    site, note = parse_site(given.take(usage))
    given.done(usage)
    if note:
        given.tell(note)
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
    boxes.set_option(name, f"network.{what}", entries)
    given.warn(boxes.sync(name))
    given.tell(f"{site} is {'now' if action == 'add' else 'no longer'} in the {what} of {name}.")
    if what == "whitelist" and action == "add":
        if network["mode"] != "selected":
            given.tell(f"It has no effect in the mode “{network['mode']}”. Only “selected” uses the whitelist.")
        if any(covers(entry, site) for entry in network["blacklist"]):
            given.tell("The blacklist blocks it, and the blacklist always wins.")
    if what == "blacklist" and action == "add":
        if needed := [needs for needs in tools.sites(settings.load(name)) if covers(site, needs)]:
            given.tell(f"Careful: the tools of this box need {', '.join(needed)}, which is now blocked.")


def install(name: str, given: Input) -> None:
    usage = f"{name} install template|apt <name>"
    kind, what = given.take(usage), given.take(usage)
    given.done(usage)
    if kind == "apt":
        done = boxes.add_package(name, what, lambda size: given.confirm(f"{what} needs {size}. Install it?"))
    elif kind == "template":
        template = templates.load(what)
        place = allow_template(template, given)
        if template.script and not template.shared:
            given.tell(template.script_text)
            if not given.confirm("This script runs as administrator inside the box, which can see its folders and logins. "
                           "Run it?"):
                raise BoxError("Nothing was changed.")
        done = boxes.add_template(name, what, lambda size: given.confirm(f"{template.name} needs {size}. Install it?"), place)
        what = template.name
    else:
        raise BoxError(f"Use it like this: box {usage}")
    if not done:
        given.tell("Nothing was installed.")
        return
    given.warn(boxes.sync(name))
    given.tell(f"{what} is installed in {name}.")


def remove(name: str, given: Input) -> None:
    usage = f"{name} remove template|apt <name>"
    kind, what = given.take(usage), given.take(usage)
    given.done(usage)
    if kind not in ("template", "apt"):
        raise BoxError(f"Use it like this: box {usage}")
    boxes.remove_tool(name, "templates" if kind == "template" else "apt", what)
    given.warn(boxes.sync(name))
    given.tell(f"{what} is removed from the settings of {name}. The next open makes a new container without it.")


ACTIONS = {
    "install": install, "remove": remove,
    "open": open_box, "stop": stop_box, "shell": shell, "edit": edit, "delete": delete,
    "folder": folder, "port": port, "net": net, "clean": clean, "idle": idle,
}


def closest(word: str, choices) -> str:
    found = difflib.get_close_matches(word, choices, 1, 0.5)
    return f" Did you mean “{found[0]}”?" if found else ""


def dispatch(words: list[str], kind: type[Input] = Input) -> None:
    if any(word in ("--help", "-h") for word in words) or words[:1] == ["help"]:
        print(HELP)
        return
    given = kind(words)
    if not given.words:
        if not given.interactive:
            command_list(given)
            return
        ready()
        from box import screen
        screen.run()
        return
    first = given.words.pop(0)
    if first in RESERVED:
        if first == "list":
            given.warn(boxes.sync_all())
        {"list": command_list, "new": command_new, "setup": command_setup, "update": command_update}[first](given)
        return
    names = settings.names()
    if first not in names:
        if first in ACTIONS and given.words and given.words[0] in names:
            raise BoxError(f"The box's name comes first: box {given.words[0]} {first}")
        raise BoxError(f"There is no box called “{first}”.{closest(first, [*names, *RESERVED])} See all boxes with: box list")
    if not given.words:
        given.warn(boxes.sync_all())
        if given.interactive:
            from box import screen
            screen.run(first)
        else:
            show_box(first, given)
        return
    action = given.words.pop(0)
    if action not in ACTIONS:
        raise BoxError(f"A box can't do “{action}”.{closest(action, ACTIONS)} See all commands with: box help")
    if action != "delete":
        given.warn(boxes.sync_all())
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
