"""The commands. They only read what was typed, and call the functions in containers.py."""

import difflib
import os
import shlex
import signal
import subprocess
import sys
import webbrowser
from pathlib import Path

from krabice import completion, containers, folders, help, network, podman, setup, settings, templates, tools, update
from krabice.common import RESERVED, Declined, KrabiceError, ago, check_name, collect, settings_file, short, show, size
from krabice.pick import pick, tick
from krabice.sites import covers, parse_site


class Input:
    """The typed words, without the options."""

    def __init__(self, words: list[str]):
        self.options: set[str] = set()
        self.words: list[str] = []
        self.values: dict[str, str] = {}
        self.used: set[str] = set()
        left = list(words)
        while left:
            word = left.pop(0)
            if word == "--as":  # the only option with a value
                self.values[word] = left.pop(0) if left else ""
            if word.startswith("--"):
                self.options.add(word)
            else:
                self.words.append(word)

    def with_words(self, words: list[str]) -> "Input":
        """Read other words, and keep talking to the owner in the same way."""
        Input.__init__(self, words)
        return self

    def option(self, name: str) -> bool:
        self.used.add(name)
        return name in self.options

    def value(self, name: str) -> str:
        if self.option(name) and not self.values[name]:
            raise KrabiceError(f"A number is missing after {name}.")
        return self.values.get(name, "")

    def take(self, usage: str) -> str:
        if not self.words:
            raise KrabiceError(f"Something is missing. Use it like this: krabice {usage}")
        return self.words.pop(0)

    def done(self, usage: str) -> None:
        extra = [*self.words, *sorted(self.options - self.used - {"--yes"})]
        if extra:
            raise KrabiceError(f"“{extra[0]}” wasn't expected here. Use it like this: krabice {usage}")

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

    def tick(self, question: str, options: list[str]) -> list[int]:
        return tick(question, options)

    def confirm(self, question: str, no: str = "No", yes: str = "Yes") -> bool:
        if "--yes" in self.options:
            return True
        if not self.interactive:
            raise KrabiceError(f"{question} Nothing was changed. Add --yes to agree.")
        return pick(question, [no, yes]) == 1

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


# ---------------------------------------------------------------- commands without a krabice

def command_list(given: Input) -> None:
    given.done("list")
    rows = containers.overview()
    if not rows:
        given.tell("There are no krabice yet. Create the first one with: krabice new")
        return
    table = [("Krabice", "Status", "Memory", "Disk", "Address")]
    table += [(r["name"], r["status"], size(r["memory"]), size(r["disk"]), r["address"]) for r in rows]
    widths = [max(len(row[column]) for row in table) for column in range(5)]
    for row in table:
        given.tell("  ".join(text.ljust(width) for text, width in zip(row, widths)).rstrip())


def command_help(words: list[str]) -> None:
    """`help net`, `net --help` and `<name> net --help` all explain net."""
    names = settings.names()
    if len(words) > 1 and (words[0] in names or not help.about(words[0])):
        words = words[1:]
    if not words or words[0] in names:
        print(help.overview())
    elif text := help.about(words[0]):
        print(text)
    else:
        raise KrabiceError(f"There is no command “{words[0]}”.{closest(words[0], [*help.GENERAL, *help.ONE])} "
                           "See all commands with: krabice help")


def command_completion(given: Input) -> None:
    usage = "completion bash"
    shell = given.take(usage)
    given.done(usage)
    if shell != "bash":
        raise KrabiceError("Only bash is supported so far. Use it like this: krabice completion bash")
    given.tell(completion.BASH)


def ready() -> None:
    if found := setup.problems():
        raise KrabiceError("This computer isn't ready yet:\n\n" + "\n\n".join(found))


def command_setup(given: Input) -> None:
    given.done("setup")
    with collect() as lines:
        ready()
    if given.interactive:
        from krabice import screen
        screen.run(welcome=True, lines=lines)
        return
    for line in lines:
        show("", line)
    given.tell("Everything is ready. Create a krabice with: krabice new")
    for template in templates.agents():
        if not template.secret.exists():
            given.tell(f"{template.name} isn't signed in yet. Sign in with: krabice agents sign-in {template.key}")


def offer_sign_in(template: templates.Template, given: Input) -> None:
    """Signing in is once for all. A single krabice only gets permission to use an agent."""
    if template.secret.exists():
        return
    if given.interactive and given.confirm(f"{template.name} isn't signed in. Sign in now? Once is enough for all krabice."):
        given.sign_in(template)
    else:
        given.tell(f"{template.name} isn't signed in yet. Sign in with: krabice agents sign-in {template.key}")


def command_agents(given: Input) -> None:
    usage = "agents [sign-in|sign-out <agent>]"
    if not given.words:
        given.done(usage)
        for template in templates.agents():
            uses = containers.used_by(template.key)
            given.tell(f"{template.name}  {'signed in' if template.secret.exists() else 'not signed in'}, "
                       + (f"used by {', '.join(uses)}" if uses else "not used by any krabice"))
        return
    action, key = given.take(usage), given.take(usage)
    given.done(usage)
    template = templates.load(key)
    if action not in ("sign-in", "sign-out") or not template.agent:
        raise KrabiceError(f"Use it like this: krabice {usage}")
    if action == "sign-in":
        given.sign_in(template)
        given.tell(f"{template.name} is signed in, once for all krabice that may use it. Those that run get the sign-in after a stop and open.")
        return
    if not template.secret.exists():
        raise KrabiceError(f"{template.name} isn't signed in.")
    if given.confirm(f"Sign out of {template.name}? No krabice can use it then, until you sign in again."):
        tools.sign_out(template)
        given.tell(f"krabice has forgotten the sign-in for {template.name}. A krabice that runs keeps it until it stops.")


def allow_folder(path: Path, given: Input) -> None:
    real = folders.check_folder(path)
    if folders.starts_programs(real) and not given.confirm(
        f"Files in {short(real)} can start programs on your computer, so a mistake there reaches outside "
        "the krabice. Add it anyway?"):
        raise Declined()


def allow_template(template: templates.Template, given: Input) -> str:
    """Ask what a template needs from the owner. Returns the folder it uses, if any."""
    if template.agree and not template.shared_folder.exists():
        if not given.confirm(f"{template.agree}\nDo you accept it?"):
            raise Declined()
        tools.fill(template, agreed=True)
    if not template.folder:
        return ""
    place = given.ask(f"Folder for {template.name}", templates.find_folder(template) or "none")
    if place == "none":
        raise KrabiceError(template.folder.get("help", "This template needs a folder."))
    return short(folders.check_folder(Path(place), system_too=True))


def proposal(name: str = "", folder: str = "") -> dict:
    """Sensible answers to all questions about a new krabice."""
    if not folder:
        try:
            folder = short(folders.check_folder(Path.cwd()))
        except KrabiceError:
            folder = "none"
    usual = settings.defaults()
    return {
        "folder": folder, "name": name or suggest_name(folder), "agents": usual["agents"],
        "templates": usual["tools"]["templates"],
        "network": usual["network"], "idle": usual["idle"],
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
        raise KrabiceError(f"The krabice “{name}” exists already. Open it with: krabice {name} open")
    return name


def command_new(given: Input) -> None:
    name = given.words.pop(0) if given.words else ""
    folder = given.words.pop(0) if given.words else ""
    given.done("new [name] [folder]")
    with collect() as lines:
        ready()
    if name:
        new_name(name)
    answers = proposal(name, folder)
    if given.interactive:
        from krabice import screen  # Textual takes a moment to load, and other commands don't need it
        answers = screen.ask_for_krabice(answers)
        if not answers:
            raise KeyboardInterrupt
    for line in lines:
        show("", line)
    create(answers, given)


def create(answers: dict, given: Input) -> None:
    name, path = new_name(answers["name"]), None
    if answers["folder"] != "none":
        path = Path(answers["folder"]).expanduser()
        allow_folder(path, given)
    chosen = [templates.load(key) for key in (*answers["agents"], *answers["templates"])]
    places = {template.key: place for template in chosen if (place := allow_template(template, given))}
    containers.create(name, path, answers["network"], answers["idle"], answers["git_name"] or f"{name} agent",
                 answers["git_email"] or f"agent@{name}.invalid", answers["agents"], answers["templates"], places)
    for template in chosen:
        if template.agent and not template.secret.exists():  # the questions have offered it already
            given.tell(f"{template.name} isn't signed in yet. Sign in once for all krabice with: krabice agents sign-in {template.key}")
    if answers["idle"] != "never":
        given.tell(f"It stops by itself after {settings.idle_text(answers['idle'])} without use. Change that with: krabice {name} idle <time>")
    given.tell(f"The krabice “{name}” is ready. Open it with: krabice {name} open")


def command_update(given: Input) -> None:
    keep_old = given.option("--keep-old")
    given.done("update [--keep-old]")
    ready()
    running = [row for row in containers.overview(disk=False) if row["kind"] not in ("stopped", "problem")]
    busy = [row["name"] for row in running if row["kind"] == "busy"]
    if busy and not given.confirm(f"Agents are working or waiting for you in {', '.join(busy)}. The update stops them. Update anyway?"):
        return
    if running and not busy and not given.confirm(
            f"{', '.join(row['name'] for row in running)}: each running krabice restarts once. Update now?"):
        return
    if not update.update(given.tell, keep_old):
        raise KrabiceError("Not everything was updated. Nothing is lost, and you can run it again with: krabice update")
    given.tell("Everything is up to date.")


# ---------------------------------------------------------------- commands for one krabice

def show_one(name: str, given: Input) -> None:
    given.done(name)
    values = settings.load_working(name)
    row = next(row for row in containers.overview() if row["name"] == name)
    given.tell(f"{name}: {row['status']}, {size(row['disk'])} on disk" + (f", {row['address']}" if row["address"] else ""))
    given.tell(f"  Network  {network.summary(values['network'])}")
    for option, label in (("allowed", "Allowed"), ("blocked", "Blocked")):
        if values["network"][option]:
            given.tell(f"  {label}  {', '.join(values['network'][option])}")
    for folder in values.folders:
        given.tell(f"  Folder   {short(folder['path'])}  {'read-only' if folder['readonly'] else 'writable'}")
    if values["agents"]:
        given.tell(f"  Agents   {', '.join(values['agents'])}")
    for kind, label in (("templates", "Tools"), ("apt", "Debian")):
        if values["tools"][kind]:
            given.tell(f"  {label:8} {', '.join(values['tools'][kind])}")
    for port in values["ports"]:
        given.tell(f"  Port     {port['krabice']} inside is http://localhost:{port['computer']}")
    if ports := values["network"]["computer_ports"]:
        given.tell(f"  Uses     port {', '.join(map(str, ports))} of your computer")
    given.tell(f"  Settings {short(settings_file(name))}")


def open_krabice(name: str, given: Input) -> None:
    sign_in = given.option("--sign-in")
    given.done(f"{name} open [--sign-in]")
    link, problems = containers.open_krabice(name, sign_in)
    given.warn(problems)
    given.visit(name, link)


def stop_krabice(name: str, given: Input) -> None:
    given.done(f"{name} stop")
    info = podman.inspect(name)
    if info and info["State"]["Running"]:
        agents = containers.busy_agents(name)
        if agents and not given.confirm(f"{agents} agent{'s are' if agents > 1 else ' is'} working or waiting for you in {name}. Stop anyway?"):
            return
    given.tell(f"{name} is stopped." if containers.stop(name) else f"{name} wasn't running.")


def shell(name: str, given: Input) -> None:
    given.done(f"{name} shell")
    if not containers.is_open(name, podman.inspect(name)):
        raise KrabiceError(f"{name} isn't running. Start it first with: krabice {name} open")
    terminal = sys.stdin.isatty()
    command = [
        "podman", "exec", "--interactive", *(["--tty"] if terminal else []),
        "--user", "0", "--privileged", "--env", "HOME=/root", "--workdir", "/root", podman.container(name),
        *podman.REDUCED_RIGHTS, "bash", *(["--rcfile", "/etc/krabice/admin-shell"] if terminal else []),
    ]
    podman.show_command(command, f"Open a terminal in {name}, as its administrator")
    message = f"You are the administrator of {name}, not of your computer. Leave with: exit"
    given.tell(f"\033[31m{message}\033[0m" if sys.stdout.isatty() and "NO_COLOR" not in os.environ else message)
    subprocess.run(command)


def edit(name: str, given: Input) -> None:
    given.done(f"{name} edit")
    command = [*shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"), str(settings_file(name))]
    podman.show_command(command, f"Open the settings of {name} in your editor")
    try:
        subprocess.run(command)
    except FileNotFoundError:
        raise KrabiceError(f"The editor “{command[0]}” isn't installed. Set another one in EDITOR.") from None
    given.warn(containers.sync(name))
    given.tell("The settings are fine.")


def delete(name: str, given: Input) -> None:
    given.done(f"{name} delete")
    work = containers.unfinished_work(name)
    if work is None:
        given.tell("krabice couldn't check whether agents left unfinished work in this krabice.")
    for copy in work or []:
        given.tell(f"  {short(copy['project'])}, {copy['branch']}: " + " and ".join(
            text for text, true in (("changes that aren't committed will be lost", copy["unsaved"]),
                                    ("not merged, the branch stays in your project", not copy["merged"]),
                                    (f"files that aren't in Git will be lost:\n{lost_files(copy) if copy['lost'] else ''}", copy["lost"])) if true))
    if not given.confirm(f"Delete the krabice “{name}” with its conversations and settings? Your project folders stay."):
        given.tell("Nothing was deleted.")
        return
    containers.delete(name)
    given.tell(f"{name} is deleted. Your project folders are untouched.")


def lost_files(copy: dict) -> str:
    rows = [(file["name"], f"{file['files']:,} files, {size(file['size'])}" if file["name"].endswith("/") else size(file["size"])) for file in copy["lost"]]
    width = max(len(name) for name, _ in rows)
    return "\n".join(f"  {name.ljust(width)}  {text}" for name, text in rows)


def clean(name: str, given: Input) -> None:
    given.done(f"{name} clean")

    def label(copy: dict) -> str:
        return copy["branch"] or f"{Path(copy['path']).name}, without a branch"

    def choose(copies: list[dict]) -> list[dict]:
        ready = [copy for copy in copies if copy["merged"] and not copy["unsaved"] and not copy["busy"]]
        if not given.interactive:
            if ready and "--yes" not in given.options:
                raise KrabiceError(f"{len(ready)} merged project cop{'ies' if len(ready) > 1 else 'y'} of T3 can be deleted. Nothing was changed. Add --yes to agree.")
            return [copy for copy in ready if not copy["lost"]]  # never lose a file without asking
        if len(ready) > 1:
            rows = [f"{label(copy)}  {size(copy['size'])}, last used {ago(copy['used'])}" for copy in ready]
            ready = [ready[number] for number in given.tick("Which of T3's merged project copies do you want to delete?", rows)]
            ask = [copy for copy in ready if copy["lost"]]
        else:
            ask = ready
        kept = []
        for copy in ask:
            text = f"Delete T3's copy “{label(copy)}”?\nMerged, {size(copy['size'])}, last used {ago(copy['used'])}."
            if copy["lost"]:
                text += f"\n\nThese files aren't in Git and would be lost:\n{lost_files(copy)}\n"
            if not given.confirm(text, "Keep it", "Delete it"):
                kept.append(copy)
        return [copy for copy in ready if copy not in kept]

    chosen: list[str] = []

    def remember(copies: list[dict]) -> list[dict]:
        picked = choose(copies)
        chosen.extend(copy["path"] for copy in picked)
        return picked

    result = containers.clean(name, remember)
    left = [copy for copy in result["left"] if copy["path"]]
    for copy in result["removed"]:
        given.tell(f"Deleted T3's copy “{label(copy)}”, {size(copy['size'])}. The branch, its commits and the conversation stay.")
    for copy in left:
        reason = ("an agent uses it" if copy["busy"] else "it has changes that aren't committed" if copy["unsaved"]
                  else f"{copy['commits']} commit{'s aren' if copy['commits'] != 1 else ' isn'}'t merged" if not copy["merged"]
                  else "you chose to keep it" if given.interactive and copy["path"] not in chosen
                  else f"these files aren't in Git and would be lost:\n{lost_files(copy)}" if copy["lost"] else "Git refused to delete it")
        given.tell(f"Kept T3's copy “{label(copy)}”, because {reason}")
    if not result["removed"] and not left:
        given.tell("T3 has no project copies here, so there is nothing to delete.")


def idle(name: str, given: Input) -> None:
    usage = f"{name} idle <time>, for example 45m, 1h30m or never"
    time = settings.idle_text(given.take(usage), short=True)
    given.done(usage)
    containers.set_option(name, "idle", time)
    given.warn(containers.sync(name))
    given.tell(f"{name} never stops by itself now." if time == "never" else f"{name} now stops after {settings.idle_text(time)} without use.")


def folder(name: str, given: Input) -> None:
    usage = f"{name} folder add|remove <folder> [--read-only]"
    action, path = given.take(usage), Path(given.take(usage))
    readonly = given.option("--read-only")
    given.done(usage)
    if action == "add":
        if not readonly:
            allow_folder(path, given)
        shown = containers.add_folder(name, path, readonly)
        given.warn(containers.sync(name))
        given.tell(f"{shown} is now in {name}, {'read-only' if readonly else 'writable'}.")
    elif action == "remove":
        shown = containers.remove_folder(name, path)
        given.warn(containers.sync(name))
        given.tell(f"{shown} is no longer in {name}. A program that was already using it may keep it open until it ends.")
    else:
        raise KrabiceError(f"Use it like this: krabice {usage}")


def number(typed: str) -> int:
    if not typed.isascii() or not typed.isdecimal() or not 1 <= int(typed) <= 65535:
        raise KrabiceError(f"“{typed}” isn't a port. Use a number from 1 to 65535, for example 5173.")
    return int(typed)


def port(name: str, given: Input) -> None:
    usage = f"{name} port add|remove <number> [--as <number>] [--network]"
    action, inside = given.take(usage), number(given.take(usage))
    for_network, wanted = given.option("--network"), given.value("--as")
    given.done(usage)
    if action == "add":
        known = {entry["krabice"]: entry["computer"] for entry in settings.load(name)["ports"]}
        if wanted:
            computer = number(wanted)
        elif inside in known or inside == network.T3_PORT:
            computer = known.get(inside, inside)
        elif (computer := containers.suggest_port(name, inside)) != inside:
            computer = number(given.ask(f"{inside} can't be used on your computer. Which number instead?", str(computer)))
        if for_network and not containers.is_open(name, podman.inspect(name)):
            raise KrabiceError(f"Other devices can only open a port while {name} runs. Start it with: krabice {name} open")
        containers.add_port(name, inside, computer)
        containers.share_port(name, inside, for_network)
        problems = containers.sync(name, ports_too=True)
        given.warn(problems)
        if any(problem.startswith(f"Port {inside} ") for problem in problems):
            return
        given.tell(f"While {name} runs, its port {inside} is at http://localhost:{computer}")
        given.tell("A small helper passes the traffic along until it stops. See all helpers with: systemctl --user list-units 'krabice-*'")
        if for_network:
            given.tell(f"Other devices in your network can open it at http://{network.address_in_network()}:{computer}\n"
                       f"Everyone in that network can do that, until {name} stops. Some features of a phone, such as its camera, "
                       "need https and don't work this way.")
    elif action == "remove":
        containers.share_port(name, inside, False)
        containers.remove_port(name, inside)
        given.warn(containers.sync(name))
        given.tell(f"Port {inside} is closed.")
    else:
        raise KrabiceError(f"Use it like this: krabice {usage}")


def net(name: str, given: Input) -> None:
    usage = (f"{name} net internet|computer|home on|off, or: krabice {name} net allowed|blocked add|remove <site>, "
             f"or: krabice {name} net computer-port add|remove <number>")
    what, action = given.take(usage), given.take(usage)
    if what == "computer-port" and action in ("add", "remove"):
        local = number(given.take(usage))
        given.done(usage)
        (containers.add_computer_port if action == "add" else containers.remove_computer_port)(name, local)
        given.warn(containers.sync(name))
        given.tell(f"Programs in {name} can {'now use' if action == 'add' else 'no longer use'} port {local} of your computer"
                   + (f", as localhost:{local}." if action == "add" else "."))
        return
    if what in network.TICKS and action in ("on", "off"):
        given.done(usage)
        containers.set_option(name, f"network.{what}", action == "on")
        given.warn(containers.sync(name))
        given.tell(f"{name} can reach now: {network.summary(settings.load(name)['network'])}.")
        if (what, action) == ("computer", "on"):
            given.tell("Servers that listen only on 127.0.0.1, such as many databases, stay closed. "
                       f"Allow one by its port with: krabice {name} net computer-port add 5432")
        return
    if what not in ("allowed", "blocked") or action not in ("add", "remove"):
        raise KrabiceError(f"Use it like this: krabice {usage}")
    site, note = parse_site(given.take(usage))
    given.done(usage)
    if note:
        given.tell(note)
    before = settings.load(name)["network"]
    entries = list(before[what])
    if action == "add":
        for entry in entries:
            if covers(entry, site):
                raise KrabiceError(f"{site} is already always {what}" + ("." if entry == site else f", because {entry} covers it."))
        entries.append(site)
    elif site not in entries:
        raise KrabiceError(f"{site} isn't in the list of what is always {what}.")
    else:
        entries.remove(site)
    containers.set_option(name, f"network.{what}", entries)
    given.warn(containers.sync(name))
    given.tell(f"{site} is {'now' if action == 'add' else 'no longer'} always {what} in {name}.")
    if what == "allowed" and action == "add" and any(covers(entry, site) for entry in before["blocked"]):
        given.tell("It is also in the list of what is always blocked, and blocking always wins.")
    if what == "blocked" and action == "add":
        for needed, why in tools.needed_sites(settings.load(name)).items():
            if covers(site, needed):
                given.tell(f"Careful: {why} needs {needed}, which is now blocked.")


def install(name: str, given: Input) -> None:
    usage = f"{name} install template|apt <name>"
    kind, what = given.take(usage), given.take(usage)
    given.done(usage)
    if kind == "apt":
        done = containers.add_package(name, what, lambda size: given.confirm(f"{what} needs {size}. Install it?"))
    elif kind == "template":
        template = templates.load(what)
        place = allow_template(template, given)
        if template.script and not template.shared:
            given.tell(template.script_text)
            if not given.confirm("This script runs as administrator inside the krabice, which can see its folders and logins. "
                           "Run it?"):
                raise Declined()
        done = containers.add_template(name, what, lambda size: given.confirm(f"{template.name} needs {size}. Install it?"), place)
        what = template.name
    else:
        raise KrabiceError(f"Use it like this: krabice {usage}")
    if not done:
        given.tell("Nothing was installed.")
        return
    given.warn(containers.sync(name))
    given.tell(f"{what} is installed in {name}.")


def remove(name: str, given: Input) -> None:
    usage = f"{name} remove template|apt <name>"
    kind, what = given.take(usage), given.take(usage)
    given.done(usage)
    if kind not in ("template", "apt"):
        raise KrabiceError(f"Use it like this: krabice {usage}")
    if kind == "template" and what in settings.load(name)["tools"]["templates"] and (warning := templates.load(what).warning):
        if not given.confirm(f"Remove {templates.load(what).name}?\n{warning}"):
            raise Declined()
    containers.remove_tool(name, "templates" if kind == "template" else "apt", what)
    given.warn(containers.sync(name))
    given.tell(f"{what} is removed from the settings of {name}. The next open makes a new container without it.")


def agent(name: str, given: Input) -> None:
    usage = f"{name} agent add|remove <agent>"
    action, key = given.take(usage), given.take(usage)
    given.done(usage)
    template = templates.load(key)
    if action == "add":
        containers.add_agent(name, key)
        offer_sign_in(template, given)
        given.warn(containers.sync(name))
        given.tell(f"{name} may use {template.name} now.")
    elif action == "remove":
        containers.remove_agent(name, key)
        given.warn(containers.sync(name))
        given.tell(f"{name} may not use {template.name} any more. You stay signed in for your other krabice.")
    else:
        raise KrabiceError(f"Use it like this: krabice {usage}")


ACTIONS = {
    "agent": agent,
    "install": install, "remove": remove,
    "open": open_krabice, "stop": stop_krabice, "shell": shell, "edit": edit, "delete": delete,
    "folder": folder, "port": port, "net": net, "clean": clean, "idle": idle,
}


def closest(word: str, choices) -> str:
    found = difflib.get_close_matches(word, choices, 1, 0.5)
    return f" Did you mean “{found[0]}”?" if found else ""


def dispatch(words: list[str], kind: type[Input] = Input) -> None:
    if words[:2] == ["completion", "words"]:  # asked by the shell, so options in there aren't for us
        print("\n".join(completion.words(words[2:])))
        return
    if any(word in ("--help", "-h") for word in words) or words[:1] == ["help"]:
        asked = [word for word in words if not word.startswith("-")]
        if asked[:1] == ["help"] and (len(asked) > 1 or words == ["help"]):
            asked = asked[1:]
        command_help(asked)
        return
    given = kind(words)
    if not given.words:
        if not given.interactive:
            command_list(given)
            return
        with collect() as lines:  # the screen has a place for them
            ready()
        from krabice import screen
        screen.run(lines=lines)
        return
    first = given.words.pop(0)
    if first in RESERVED:
        if first == "list":
            given.warn(containers.sync_all())
        {"list": command_list, "new": command_new, "setup": command_setup, "update": command_update,
         "completion": command_completion, "agents": command_agents}[first](given)
        return
    names = settings.names()
    if first not in names:
        if first in ACTIONS and given.words and given.words[0] in names:
            raise KrabiceError(f"The krabice's name comes first: krabice {given.words[0]} {first}")
        raise KrabiceError(f"There is no krabice called “{first}”.{closest(first, [*names, *RESERVED])} See all krabice with: krabice list")
    if not given.words:
        if given.interactive:  # the screen looks at the settings files itself
            from krabice import screen
            screen.run(first)
        else:
            given.warn(containers.sync_all())
            show_one(first, given)
        return
    action = given.words.pop(0)
    if action not in ACTIONS:
        raise KrabiceError(f"A krabice can't do “{action}”.{closest(action, ACTIONS)} See all commands with: krabice help")
    if action != "delete":
        given.warn(containers.sync_all())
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
    except Declined as answer:
        print(answer)
        return 1
    except KrabiceError as error:
        print(error, file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 130
