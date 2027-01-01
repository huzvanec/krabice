"""The commands. They only read what was typed, and call the functions in containers.py."""

import difflib
import os
import shlex
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from krabice import __version__, bundles, completion, containers, folders, help, network, nvidia, podman, settings, setup, tools, update
from krabice.common import CONFIG, DATA, RESERVED, Declined, KrabiceError, ago, check_new_name, collect, expand, listed, settings_file, short, show, size
from krabice.pick import pick, tick
from krabice.sites import covers, is_address, parse_site


class Input:
    """The typed words, without the options."""

    def __init__(self, words: list[str]):
        self.options: set[str] = set()
        self.words: list[str] = []
        self.values: dict[str, str] = {}
        self.used: set[str] = set()
        self.warned: list[str] = []
        self.about = ""  # the krabice that the command is for
        self.before = None  # what has to happen first, once all words are known to be right
        left = list(words[1:] if words[:1] == ["--"] else words)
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
            raise KrabiceError(f"Missing number after {name}")
        return self.values.get(name, "")

    def take(self, usage: str) -> str:
        if not self.words:
            raise KrabiceError(f"Usage: krabice {usage}")
        return self.words.pop(0)

    def take_all(self, usage: str) -> list[str]:
        """All words that are left, at least one, and each only once."""
        found = [self.take(usage), *self.words]
        self.words = []
        return list(dict.fromkeys(found))

    def choose(self, start: str, usage: dict[str, str]) -> tuple[str, str]:
        """One of a few words, and how to use it. `usage` has what follows each word."""
        lines = "\n".join(f"Usage: krabice {start} {word} {rest}".rstrip() for word, rest in usage.items())
        if not self.words:
            raise KrabiceError(lines)
        word = self.words.pop(0)
        if word not in usage:
            raise KrabiceError(f"Unknown word “{word}”.{closest(word, usage)}\n{lines}")
        return word, f"{start} {word} {usage[word]}".rstrip()

    def done(self, usage: str) -> None:
        """Every word was taken. Refuse others, before anything happens."""
        extra = [*self.words, *sorted(self.options - self.used - {"--yes"})]
        if extra:
            raise KrabiceError(f"Unexpected word “{extra[0]}”\nUsage: krabice {usage}")
        before, self.before = self.before, None
        if before:
            self.warn(before())

    # How a command talks to the owner. The screen replaces these.

    @property
    def interactive(self) -> bool:
        return "--yes" not in self.options and sys.stdin.isatty() and sys.stdout.isatty()

    def tell(self, text: str) -> None:
        print(text, flush=True)

    def warn(self, problems: list[str]) -> None:
        for problem in problems:
            if problem not in self.warned and f"“{self.about}”: {problem}" not in self.warned:  # the look at all krabice found it already
                self.tell(f"Note: {problem}")
            self.warned.append(problem)

    def ask(self, question: str, default: str) -> str:
        return (input(f"{question} [{default}]: ").strip() or default) if self.interactive else default

    def tick(self, question: str, options: list[str]) -> list[int]:
        return tick(question, options)

    def read(self, title: str, text: str) -> None:
        """Something the owner needs to read before the next question."""
        self.tell(f"{title}:\n{text}")

    def confirm(self, question: str, no: str = "No", yes: str = "Yes") -> bool:
        if "--yes" in self.options:
            return True
        if not self.interactive:
            raise KrabiceError(question + ("\n" if "\n" in question else " ") + "Nothing changed. Confirm with --yes")
        return pick(question, [no, yes]) == 1

    def after_internet_off(self, name: str) -> None:
        """Everything is blocked already. Say what isn't, and offer to allow what agents and bundles need."""
        values = settings.load(name)
        if allowed := network.allowed_sites(values["network"]):
            self.tell(f"Still allowed: {', '.join(allowed)}")
        closed = tools.closed_sites(values)
        show_closed(name, self, closed, not self.interactive)
        if not closed or not self.interactive:
            return
        ticked = self.tick("Sites to allow", [bundles.load(key).short_name for key in closed])
        if not ticked:
            self.tell("Sites stay blocked")
            return
        sites = dict.fromkeys(site for number, found in enumerate(closed.values()) if number in ticked for site in found)
        change_net(name, "allowed", [*values["network"]["allowed"], *sites], self)
        self.tell(f"Reachable from “{name}”: {network.summary(settings.load(name)['network'])}")

    def sign_in(self, bundle: bundles.Bundle) -> None:
        tools.sign_in(bundle)

    def visit(self, name: str, link: str) -> None:
        """Show a page in the browser. The link can hold a one-time sign-in."""
        if not browse(link):
            self.tell(f"Open in your browser: {link}")
        else:
            self.tell(f"Opened T3 in your browser: {link.partition('/pair')[0]}")

    def hand_over(self, name: str, link: str) -> None:
        """Give the owner a sign-in link for a browser of their choice. Opening it anywhere else would use it up."""
        self.tell(f"Open this link in the other browser. {LINK_LIMITS}\n{link}")


LINK_LIMITS = "Valid once, for 5 minutes."  # T3's default for `t3 pair`


def browse(link: str) -> bool:
    """A browser keeps printing for as long as it runs, so it must not get the owner's terminal."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    code = "import sys, webbrowser; sys.exit(not webbrowser.open(sys.argv[1]))"
    return not subprocess.run([sys.executable, "-I", "-c", code, link], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


# ---------------------------------------------------------------- commands without a krabice

def command_list(given: Input) -> None:
    given.done("list")
    rows = containers.overview()
    if not rows:
        given.tell("No krabice yet. Create one with: krabice new")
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
        raise KrabiceError(f"Unknown command “{words[0]}”.{closest(words[0], [*help.GENERAL, *help.ONE])} "
                           "List with: krabice help")


def ready() -> None:
    if found := setup.problems():
        raise KrabiceError("Missing requirements:\n\n" + "\n\n".join(found))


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
    given.tell("Ready. Create a krabice with: krabice new")
    for bundle in bundles.agents():
        if not bundle.secret.exists():
            given.tell(f"Not signed in to {bundle.name}. Sign in with: krabice agents sign-in {bundle.key}")


def offer_sign_in(bundle: bundles.Bundle, given: Input) -> None:
    """Signing in is once for all. A single krabice only gets permission to use an agent."""
    if bundle.secret.exists():
        return
    if given.interactive and given.confirm(f"Sign in to {bundle.name} now? Once for all krabice."):
        given.sign_in(bundle)
    else:
        given.tell(f"Not signed in to {bundle.name}. Sign in with: krabice agents sign-in {bundle.key}")


def command_version(given: Input) -> None:
    given.done("version")
    rows(given, f"krabice v{__version__}", [
        ("Binary", short(os.path.abspath(sys.argv[0]))), ("Config", short(CONFIG)), ("Data", short(DATA))])


def command_agents(given: Input) -> None:
    usage = "agents [sign-in|sign-out <agent>]"
    if not given.words:
        given.done(usage)
        for bundle in bundles.agents():
            uses = containers.used_by(bundle.key)
            given.tell(f"{bundle.name}  {'signed in' if bundle.secret.exists() else 'not signed in'}, "
                       + (f"used by {', '.join(uses)}" if uses else "unused"))
        return
    action, usage = given.choose("agents", {"sign-in": "<agent>", "sign-out": "<agent>"})
    bundle = load_agent(given.take(usage))
    given.done(usage)
    if action == "sign-in":
        given.sign_in(bundle)
        given.tell(f"Signed in to {bundle.name} for all krabice. Running ones need a restart.")
        return
    if not bundle.secret.exists():
        raise KrabiceError(f"Not signed in to {bundle.name}")
    if given.confirm(f"Sign out of {bundle.name} for all krabice?"):
        tools.sign_out(bundle)
        given.tell(f"Signed out of {bundle.name}. Running krabice keep the sign-in until they stop.")
        given.tell("\nWarning: The token is still valid. Revoke it in your account's settings.")


def load_agent(key: str) -> bundles.Bundle:
    if key not in (known := bundles.keys("agents")):
        raise KrabiceError(f"Unknown agent “{key}”.{closest(key, known)} Available: {', '.join(known)}")
    return bundles.load(key)


def load_software(key: str) -> bundles.Bundle:
    if key not in (known := bundles.keys("bundles")):
        raise KrabiceError(f"Unknown bundle “{key}”.{closest(key, known)} Available: {', '.join(known)}")
    return bundles.load(key)


def allow_folder(path: Path, given: Input) -> None:
    real = folders.check_folder(path)
    if folders.starts_programs(real) and not given.confirm(
        f"Add {short(real)} anyway?\nFiles in it can start programs on your computer, outside the krabice."):
        raise Declined()


def named(chosen: list[bundles.Bundle]) -> str:
    names = listed([f"{'the agent' if bundle.agent else 'the bundle'} {bundle.name}" for bundle in chosen])
    return names[0].upper() + names[1:]


def rules_warning(chosen: list[bundles.Bundle]) -> str:
    rules = set().union(*(bundle.rules for bundle in chosen))
    dangers = ["kernel vulnerabilities"] * bool(rules - {"add_nvidia_devices"})
    dangers += ["vulnerabilities in NVIDIA's driver"] * ("add_nvidia_devices" in rules)
    return (f"{named(chosen)} {'loosens' if len(chosen) == 1 else 'loosen'} the restrictions of this krabice.\n"
            f"Less protection against {listed(dangers)}.")


def allow_rules(chosen: list[bundles.Bundle], given: Input, question: str) -> None:
    if not given.confirm(f"{rules_warning(chosen)}\n{question}"):
        raise Declined()


def allow_new_rules(name: str, given: Input) -> None:
    """Ask when a bundle loosens something since its installation, or was added in the settings file."""
    if rules := containers.new_rules(name):
        chosen = [bundle for bundle in tools.chosen(settings.load_working(name)) if bundle.rules & rules]
        agreed = set().union(*(bundle.rules for bundle in chosen)) & set(containers.state(name).get("container_rules", []))
        if agreed - {"add_nvidia_devices"} and "add_nvidia_devices" not in rules:  # the owner knows the warning already
            if not given.confirm(f"{named(chosen)} also need{'s' if len(chosen) == 1 else ''} {listed(sorted(rules))}. Allow it?"):
                raise Declined()
        else:
            allow_rules(chosen, given, f"Allow it for “{name}”?")
        containers.agree_to_rules(name, rules)


def allow_start(name: str, given: Input) -> None:
    """Like above, but only if it doesn't run already: what runs has the old rules, and a new container needs a restart."""
    try:
        if not containers.new_rules(name) or containers.is_open(name, podman.inspect(name)):
            return
    except KrabiceError:
        return  # the start says it, or a note if it runs
    allow_new_rules(name, given)


def check_computer(bundle: bundles.Bundle) -> None:
    """Say what the computer is missing for this bundle before the owner chooses it, not at the next start."""
    if "add_nvidia_devices" in bundle.rules:
        nvidia.prepare_devices()
    if bundle.mount_nvidia_driver:
        nvidia.driver_files()


def allow_bundle(bundle: bundles.Bundle, given: Input, agreed: bool = False) -> str:
    """Ask what a bundle needs from the owner. Returns the folder it uses, if any. With `agreed`, its rules are allowed already."""
    check_computer(bundle)
    if bundle.rules and not agreed:
        allow_rules([bundle], given, "Install it?")
    if bundle.agree and not bundle.shared_folder.exists():
        if not given.confirm(f"{bundle.agree}\nAccept?"):
            raise Declined()
        tools.fill(bundle, agreed=True)
    if not bundle.folder:
        return ""
    place = given.ask(f"Folder for {bundle.name}", bundles.find_folder(bundle) or "none")
    if place == "none":
        raise KrabiceError(bundle.folder.get("help", "This bundle needs a folder."))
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
        "bundles": usual["software"]["bundles"], "agreed": set(),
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
    check_new_name(name)
    if name in settings.names():
        raise KrabiceError(f"“{name}” already exists. Open with: krabice {name} open")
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
    chosen = [bundles.load(key) for key in (*answers["agents"], *answers["bundles"])]
    places = {bundle.key: place for bundle in chosen if (place := allow_bundle(bundle, given, bundle.key in answers["agreed"]))}
    containers.create(name, path, answers["network"], answers["idle"], answers["git_name"] or f"{name} agent",
                 answers["git_email"] or f"agent@{name}.invalid", answers["agents"], answers["bundles"], places)
    containers.agree_to_rules(name, set().union(*(bundle.rules for bundle in chosen)))
    for bundle in chosen:
        if bundle.agent and not bundle.secret.exists():  # the questions have offered it already
            given.tell(f"Not signed in to {bundle.name}. Sign in with: krabice agents sign-in {bundle.key}")
    for problem in containers.newly_closed(name):
        given.tell(problem)
    if answers["idle"] != "never":
        given.tell(f"Stops after {settings.idle_text(answers['idle'])} idle. Change with: krabice {name} idle <time>")
    given.tell(f"Created “{name}”. Open with: krabice {name} open")


RECREATED = "Recreates every krabice. Conversations and home folders stay, changes from a root shell are lost."


def command_update(given: Input) -> None:
    keep_old = given.option("--keep-old")
    given.done("update [--keep-old]")
    ready()
    running = [row for row in containers.overview(disk=False) if row["kind"] not in ("stopped", "problem")]
    busy = [row["name"] for row in running if row["kind"] == "busy"]
    if busy and not given.confirm(f"Update everything and interrupt agents?\nWorking or waiting in: {', '.join(busy)}. {RECREATED}"):
        raise Declined()
    if running and not busy and not given.confirm(
            f"Update everything?\n{RECREATED}\n\nStopping briefly: {', '.join(row['name'] for row in running)}"):
        raise Declined()
    if not update.update(given.tell, keep_old):
        raise KrabiceError("Update incomplete, nothing lost. Try again with: krabice update")
    given.tell("Everything up to date")


# ---------------------------------------------------------------- commands for one krabice

def rows(given: Input, title: str, found: list[tuple], empty: str = "none") -> None:
    """A title, and below it rows in columns."""
    given.tell(title if found else f"{title}: {empty}")
    widths = [max(len(str(row[column])) for row in found) for column in range(len(found[0]))] if found else []
    for row in found:
        given.tell("  " + "  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip())


def show_one(name: str, given: Input) -> None:
    given.done(name)
    values = settings.load_working(name)
    row = next(row for row in containers.overview() if row["name"] == name)
    given.tell(f"{name}: {row['status']}, {size(row['disk'])} on disk" + (f", {row['address']}" if row["address"] else ""))
    closed = [bundles.load(key).short_name for key in tools.closed_sites(values)]
    lines = [("Network", network.summary(values["network"]) + (f", sites of {listed(closed)} blocked" if closed else ""))]
    lines += [(label, ", ".join(values["network"][option])) for option, label in (("allowed", "Allowed"), ("blocked", "Blocked"))]
    lines += [("Folder", f"{short(folder['path'])}  {access(folder)}") for folder in values.folders]
    indent = 13  # as wide as the labels
    lines += [("Internal", shown.replace("\n", "\n" + " " * indent))
              for shown in internal_rows(containers.internal_folders(name, values, row.get("process")), terminal_width() - indent)]
    lines += [("Agents", ", ".join(values["agents"])), ("Bundles", ", ".join(values["software"]["bundles"])), ("Packages", ", ".join(values["software"]["apt"]))]
    lines += [("Port", f"{port['krabice']} inside is http://localhost:{port['computer']}") for port in values["ports"]]
    lines += [("Host port", str(port)) for port in values["network"]["host_ports"]]
    lines += [("Settings", short(settings_file(name)))]
    for label, value in lines:
        if value:
            given.tell(f"  {label:10} {value}")


def open_krabice(name: str, given: Input) -> None:
    sign_in = given.option("--sign-in")
    given.done(f"{name} open [--sign-in]")
    allow_start(name, given)
    link, problems = containers.open_krabice(name, sign_in)
    given.warn(problems)
    if sign_in:
        given.hand_over(name, link)
    else:
        given.visit(name, link)


def start_krabice(name: str, given: Input) -> None:
    given.done(f"{name} start")
    allow_start(name, given)
    link, problems = containers.open_krabice(name, link=False)
    given.warn(problems)
    given.tell(f"“{name}” is running: {link}")


def agents_at_work(count: int | None) -> str:
    return f"{count} agent{'s' * (count > 1)} working or waiting for you" if count else ""


def stop_krabice(name: str, given: Input) -> None:
    given.done(f"{name} stop")
    info = podman.inspect(name)
    if info and info["State"]["Running"]:
        agents = agents_at_work(containers.busy_agents(name))
        if agents and not given.confirm(f"Stop “{name}” anyway?\n{agents}"):
            raise Declined(f"“{name}” keeps running")
    given.tell(f"Stopped “{name}”" if containers.stop(name) else f"“{name}” wasn't running")


def restart(name: str, given: Input) -> None:
    given.done(f"{name} restart")
    allow_new_rules(name, given)
    info = podman.inspect(name)
    if info and info["State"]["Running"]:
        agents, recreate = agents_at_work(containers.busy_agents(name)), containers.needs_new_container(name)
        text = f"{agents}. " if agents else ""
        text += "Ends all agents, web servers and terminals. Conversations and files stay."
        if recreate:
            text += "\n\nA changed setting needs a new container. Changes from a root shell are lost, except in the home folder."
        if not given.confirm(f"Restart “{name}”?\n{text}"):
            raise Declined(f"“{name}” keeps running")
        containers.check_start(name, settings.load_working(name))  # if this fails, it keeps running
        containers.stop(name)
    try:
        link, problems = containers.open_krabice(name, link=False)
    except KrabiceError as error:
        raise KrabiceError(f"{error}\n  “{name}” is stopped. Start with: krabice {name} start") from None
    given.warn(problems)
    given.tell(f"Restarted “{name}”: {link}")


def shell(name: str, given: Input) -> None:
    given.done(f"{name} shell")
    if not containers.is_open(name, podman.inspect(name)):
        raise KrabiceError(f"“{name}” is stopped. Start with: krabice {name} start")
    terminal = sys.stdin.isatty()
    command = [
        "podman", "exec", "--interactive", *(["--tty"] if terminal else []),
        "--user", "0", "--privileged", "--env", "HOME=/root", "--workdir", "/root", podman.container(name),
        *podman.REDUCED_RIGHTS, "bash", *(["--rcfile", "/etc/krabice/admin-shell"] if terminal else []),
    ]
    podman.show_command(command, f"Open a root shell in “{name}”")
    given.tell(f"Opening a root shell in “{name}”")
    given.warn(["Changes made here may be lost (e.g. with krabice update)"])
    subprocess.run(command, cwd=podman.START_FOLDER)


def edit(name: str, given: Input) -> None:
    given.done(f"{name} edit")
    command = [*shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"), str(settings_file(name))]
    podman.show_command(command, f"Open the settings of “{name}” in your editor")
    try:
        subprocess.run(command)
    except FileNotFoundError:
        raise KrabiceError(f"Editor “{command[0]}” not found. Set another in EDITOR.") from None
    given.warn(containers.sync(name))
    given.tell("Settings checked")


def delete(name: str, given: Input) -> None:
    given.done(f"{name} delete")
    work, lines = containers.unfinished_work(name), []
    if work is None:
        lines.append("Couldn't check for unfinished work of agents")
    for copy in work or []:
        lines.append(f"  {short(copy['project'])}, {copy['branch']}: " + " and ".join(
            text for text, true in (("uncommitted changes will be lost", copy["unsaved"]),
                                    ("unmerged, the branch stays in your project", not copy["merged"]),
                                    (f"files not in Git will be lost:\n{lost_files(copy) if copy['lost'] else ''}", copy["lost"]),
                                    (f"unreadable folders will be lost:\n{closed_folders(copy)}", copy["closed"])) if true))
    if "--yes" in given.options and lines:
        given.tell("\n".join(lines))
    # In the question itself: the screen shows everything else only when the command has ended.
    if not given.confirm("\n".join([f"Delete “{name}” with its conversations and settings?\nProject folders and Git backups stay.", *([""] + lines if lines else [])])):
        raise Declined("Nothing deleted")
    containers.delete(name)
    given.tell(f"Deleted “{name}”. Project folders untouched.")


def lost_files(copy: dict) -> str:
    rows = [(file["name"], f"{file['files']:,} files, {size(file['size'])}" if file["name"].endswith("/") else size(file["size"])) for file in copy["lost"]]
    width = max(len(name) for name, _ in rows)
    return "\n".join(f"  {name.ljust(width)}  {text}" for name, text in rows)


def closed_folders(copy: dict) -> str:
    return "\n".join(f"  {folder['name']}" for folder in copy["closed"])


def open_folders(copy: dict) -> str:
    """The commands that make a closed copy possible to delete. Only the agent's own folders can be opened up."""
    return "\n".join(f"  {'chmod -R u+rwX' if folder['own'] else 'podman unshare rm -r'} {shlex.quote(str(Path(copy['path'], folder['name'])))}" for folder in copy["closed"])


def clean(name: str, given: Input) -> None:
    given.done(f"{name} clean")

    def label(copy: dict) -> str:
        return copy["branch"] or f"{Path(copy['path']).name}, without a branch"

    def choose(copies: list[dict]) -> list[dict]:
        ready = [copy for copy in copies if copy["merged"] and not copy["unsaved"] and not copy["busy"] and not copy["closed"]]
        if not given.interactive:
            if ready and "--yes" not in given.options:
                raise KrabiceError(f"{len(ready)} merged project cop{'ies' if len(ready) > 1 else 'y'} to delete. Nothing changed. Confirm with --yes")
            return [copy for copy in ready if not copy["lost"]]  # never lose a file without asking
        if len(ready) > 1:
            rows = [f"{label(copy)}  {size(copy['size'])}, last used {ago(copy['used'])}" for copy in ready]
            ready = [ready[number] for number in given.tick("Merged project copies to delete", rows)]
            ask = [copy for copy in ready if copy["lost"]]
        else:
            ask = ready
        kept = []
        for copy in ask:
            text = f"Delete project copy “{label(copy)}”?\nMerged, {size(copy['size'])}, last used {ago(copy['used'])}."
            if copy["lost"]:
                text += f"\n\nFiles not in Git, will be lost:\n{lost_files(copy)}\n"
            if not given.confirm(text, "Keep", "Delete"):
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
        given.tell(f"Deleted project copy “{label(copy)}”, {size(copy['size'])}. Branch, commits and conversation stay.")
    for copy in left:
        if copy["broken"]:
            given.tell(f"Only partly deleted project copy “{label(copy)}”. Remaining files: {short(copy['path'])}")
            continue
        reason = ("used by an agent" if copy["busy"] else "uncommitted changes" if copy["unsaved"]
                  else f"{copy['commits']} unmerged commit{'s' * (copy['commits'] != 1)}" if not copy["merged"]
                  else "folders the agent can't fully read or change:\n"
                       f"{closed_folders(copy)}\nTo delete them, run this in T3's terminal, then clean again:\n{open_folders(copy)}" if copy["closed"]
                  else "your choice" if given.interactive and copy["path"] not in chosen
                  else f"files not in Git:\n{lost_files(copy)}" if copy["lost"] else "Git refused to delete it")
        given.tell(f"Kept project copy “{label(copy)}”: {reason}")
    if not result["removed"] and not left:
        given.tell("No project copies to delete")


def idle(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} idle [time]")
        limit = settings.load_working(name)["idle"]
        row = next(row for row in containers.overview(disk=False) if row["name"] == name)
        given.tell(f"Idle limit of “{name}”: {settings.idle_text(limit)}")
        given.tell(f"Now: {row['status']}")
        return
    time = settings.idle_text(given.words.pop(0), short=True)
    given.done(f"{name} idle [time]")
    containers.set_option(name, "idle", time)
    given.warn(containers.sync(name))
    given.tell(f"Idle limit of “{name}”: {settings.idle_text(time)}")


def memory(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} memory [limit]")
        limit = settings.load_working(name)["memory"]
        row = next(row for row in containers.overview(disk=False) if row["name"] == name)
        given.tell(memory_limit(name, limit))
        given.tell(f"Now: {size(row['memory']) if row['memory'] else row['status']}")
        return
    limit = settings.memory_text(given.words.pop(0), short=True)
    given.done(f"{name} memory [limit]")
    containers.set_option(name, "memory", limit)
    given.warn(containers.sync(name))
    given.tell(memory_limit(name, limit))


def memory_limit(name: str, limit: str) -> str:
    return f"Memory limit of “{name}”: {settings.memory_text(limit)}"


def internal_rows(folders: list[dict], room: int) -> list[str]:
    """Each folder's path on the computer, where it is in the krabice if that differs, and its access. These are columns
    if they all fit into the room, or else everything after the path is on a second line. The folders of an agent or a
    bundle are indented below its name."""
    found = []
    for folder in folders:
        bundle = folder.get("bundle")
        found.append((f"{'Agent' if bundle.agent else 'Bundle'} {bundle.key}" if bundle else "", "  " if bundle else "", short(folder["path"]),
                      f"at {folder['target']}" if folder["target"] != folder["path"] else "", access(folder)))
    first, second, third = (max((len(text) for text in column), default=0) for column in (
        [indent + path for _, indent, path, _, _ in found], [row[3] for row in found], [row[4] for row in found]))
    shown, before = [], ""
    for title, indent, path, target, rights in found:
        if title != before:
            shown.append(title)
            before = title
        if first + second + third + 4 <= room:
            shown.append(f"{indent + path:{first}}  {target:{second}}  {rights}")
        else:
            shown.append(f"{indent}{path}\n{indent}  {target + '  ' if target else ''}{rights}")
    return shown


def terminal_width() -> int:
    """Without a terminal, such as in a pipe, there is room for everything."""
    return shutil.get_terminal_size((100_000, 24)).columns


def access(folder: dict) -> str:
    return "read-only" if folder["readonly"] else "writable"


def folder(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} folder")
        values, info = settings.load_working(name), podman.inspect(name)
        rows(given, f"Folders of “{name}”", [(short(entry["path"]), access(entry)) for entry in values.folders])
        process = info["State"]["Pid"] if info and info["State"]["Running"] else None
        given.tell(f"\nInternal folders of “{name}”")
        for shown in internal_rows(containers.internal_folders(name, values, process), terminal_width() - 2):
            given.tell("  " + shown.replace("\n", "\n  "))
        return
    action, usage = given.choose(f"{name} folder", {"add": "<folder> [--read-only]", "remove": "<folder>"})
    path = Path(given.take(usage))

    def waits(shown: str) -> bool:
        return containers.folder_waits(name, expand(shown))

    if action == "add":
        readonly = given.option("--read-only")
        known = str(folders.check_folder(path)) in [entry["path"] for entry in settings.load(name).folders]
        given.done(usage)
        if not readonly:
            allow_folder(path, given)
        shown = containers.add_folder(name, path, readonly)
        given.warn(containers.sync(name))
        rights, later = "read-only" if readonly else "writable", ", active after a restart" if waits(shown) else ""
        given.tell((f"Made {shown} {rights} in “{name}”" if known else f"Added {shown} to “{name}” ({rights})") + later)
    else:
        given.done(usage)
        shown = containers.remove_folder(name, path)
        given.warn(containers.sync(name))
        given.tell(f"Removed {shown} from “{name}”" + (", active after a restart" if waits(shown) else ""))


def number(typed: str) -> int:
    if not typed.isascii() or not typed.isdecimal() or not 1 <= int(typed) <= 65535:
        raise KrabiceError(f"Invalid port “{typed}”. Use 1 to 65535, such as 5173.")
    return int(typed)


def port(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} port")
        shared = containers.shared_ports(name) if containers.is_open(name, podman.inspect(name)) else []
        rows(given, f"Open ports of “{name}”", [
            (entry["krabice"], f"http://localhost:{entry['computer']}",
             f"in your network: http://{network.address_in_network()}:{entry['computer']}" if entry["krabice"] in shared else "")
            for entry in settings.load_working(name)["ports"]])
        return
    action, usage = given.choose(f"{name} port", {"add": "<port> [--as <port>] [--network]", "remove": "<port>"})
    inside = number(given.take(usage))
    if action == "remove":
        given.done(usage)
        containers.share_port(name, inside, False)
        containers.remove_port(name, inside)
        given.warn(containers.sync(name))
        given.tell(f"Closed port {inside} of “{name}”")
        return
    for_network, wanted = given.option("--network"), given.value("--as")
    computer = number(wanted) if wanted else 0
    given.done(usage)
    known = {entry["krabice"]: entry["computer"] for entry in settings.load(name)["ports"]}
    if computer:
        pass
    elif inside in known or inside == network.T3_PORT:
        computer = known.get(inside, inside)
    elif (computer := containers.suggest_port(name, inside)) != inside:
        computer = number(given.ask(f"Port on your computer ({inside} is taken)", str(computer)))
    if for_network and not containers.is_open(name, podman.inspect(name)):
        raise KrabiceError(f"--network needs a running krabice. Start with: krabice {name} start")
    containers.add_port(name, inside, computer)
    containers.share_port(name, inside, for_network)
    problems = containers.sync(name, ports_too=True)
    given.warn(problems)
    if any(problem.startswith(f"Couldn't open port {inside}:") for problem in problems):
        return
    given.tell(f"Opened port {inside} of “{name}” while it runs: http://localhost:{computer}")
    if for_network:
        given.tell(f"\nIn your network: http://{network.address_in_network()}:{computer}\n"
                   f"Open to everyone there until “{name}” stops. Features that need https, such as a phone's camera, don't work.")
    given.tell("\nList all port forwarders with:\n  systemctl --user list-units 'krabice-*'")


def host_port(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} host-port")
        rows(given, f"Ports of your computer open to “{name}”", [
            (local, f"localhost:{local} inside") for local in settings.load_working(name)["network"]["host_ports"]])
        return
    action, usage = given.choose(f"{name} host-port", {"add": "<port>", "remove": "<port>"})
    local = number(given.take(usage))
    given.done(usage)
    if action == "add":
        if not given.confirm(f"Give “{name}” access to port {local} on this computer?"):
            raise Declined()
        containers.add_host_port(name, local)
    else:
        containers.remove_host_port(name, local)
    given.warn(containers.sync(name))
    given.tell(f"Opened port {local} of your computer to “{name}”, as localhost:{local}" if action == "add"
               else f"Closed port {local} of your computer to “{name}”")


def show_net(name: str, given: Input) -> None:
    values = settings.load_working(name)
    rules, needed = values["network"], tools.needed_sites(values)
    rows(given, f"Reachable networks from “{name}”", [(f"[{'x' if rules[tick] else ' '}] {tick}", network.addresses(tick)) for tick in network.TICKS])
    rows(given, "Always allowed", [(site, f"for {needed[site]}" if site in needed else "") for site in rules["allowed"]])
    if ports := rules["host_ports"]:
        rows(given, "Reachable ports of this computer", [(port, f"localhost:{port} inside") for port in ports])
    rows(given, "Always blocked", [(site,) for site in rules["blocked"]])
    show_closed(name, given, tools.closed_sites(values))


def show_closed(name: str, given: Input, closed: dict[str, list[str]], how: bool = True) -> None:
    """What agents and bundles need, but can't reach. `how` also tells the command that allows it."""
    if closed:
        rows(given, "Needed sites, blocked while the internet is off", [
            (*((key, bundles.load(key).short_name) if site == sites[0] else ("", "")), site) for key, sites in closed.items() for site in sites])
        if how:
            given.tell(f"Allow them with:\n  krabice {name} net allowed add {' '.join(closed)}")


def change_net(name: str, option: str, value, given: Input) -> None:
    """Save and apply it. The owner just chose this, so nobody has to tell them which sites are blocked now."""
    containers.set_option(name, f"network.{option}", value)
    containers.newly_closed(name)
    given.warn(containers.sync(name))


def offer_sites(name: str, bundle: bundles.Bundle, given: Input) -> None:
    """What a new agent or bundle needs stays blocked with the internet off, unless the owner allows it. --yes doesn't."""
    values = settings.load(name)
    if not (closed := tools.closed_sites(values).get(bundle.key)):
        return
    if not given.interactive:
        given.tell(f"Internet off for “{name}”, blocked sites of {bundle.short_name}: {listed(closed)}. Allow with:\n  krabice {name} net allowed add {bundle.key}")
    elif given.confirm(f"Allow {bundle.short_name}'s sites?\nBlocked while the internet is off: {listed(closed)}", "Keep them blocked", "Allow them"):
        change_net(name, "allowed", [*values["network"]["allowed"], *closed], given)


def offer_to_forget(name: str, bundle: bundles.Bundle, given: Input) -> None:
    """The sites of an agent or a bundle that was removed can still be in the allowed list."""
    values = settings.load(name)
    allowed, needed = values["network"]["allowed"], tools.needed_sites(values)
    if not (left := [site for site in bundle.sites if site in allowed and site not in needed]):
        return
    if not given.interactive:
        given.tell(f"Allowed sites no longer needed in “{name}”: {listed(left)}. Remove with:\n  krabice {name} net allowed remove {' '.join(left)}")
    elif given.confirm(f"Remove {bundle.short_name}'s sites too?\nNo longer needed: {listed(left)}", "Keep them allowed", "Remove them"):
        change_net(name, "allowed", [site for site in allowed if site not in left], given)


def allow_servers(name: str, given: Input):
    """For an installation with the internet off."""
    return lambda servers: given.confirm(
        f"Allow {listed(servers)} during the installation?\nNeeded because the internet is off. "
        f"Until the installation ends, programs in “{name}” can reach them too.")


def named_sites(word: str, kind: str) -> tuple[str, list[str], str]:
    """What was typed for a list: how to call it, its sites, and maybe a note. A site always has a dot, and an agent or a bundle never."""
    if kind == "allowed" and "." not in word and word in bundles.keys():
        bundle = bundles.load(word)
        if not bundle.sites:
            raise KrabiceError(f"No sites needed by {bundle.short_name}")
        return f"{bundle.short_name}'s sites", bundle.sites, ""
    site, note = parse_site(word)
    return site, [site], note


def net(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} net")
        show_net(name, given)
        return
    what, usage = given.choose(f"{name} net", {
        **dict.fromkeys(network.TICKS, "on|off"), "allowed": "add|remove <site, agent or bundle>...", "blocked": "add|remove <site>..."})
    if what in network.TICKS:
        action, usage = given.choose(f"{name} net {what}", {"on": "", "off": ""})
        given.done(usage)
        change_net(name, what, action == "on", given)
        given.tell(f"Reachable from “{name}”: {network.summary(settings.load(name)['network'])}")
        if (what, action) == ("computer", "on"):
            given.tell(f"\nAddress of this computer in “{name}”: {network.COMPUTER}\n\n"
                       f"For services that listen only on 127.0.0.1:\n  krabice {name} host-port add <port>")
        if (what, action) == ("internet", "off"):
            given.after_internet_off(name)
        return
    action, usage = given.choose(f"{name} net {what}", dict.fromkeys(("add", "remove"), "<site, agent or bundle>..." if what == "allowed" else "<site>..."))
    typed = [named_sites(word, what) for word in given.take_all(usage)]
    given.done(usage)
    before = settings.load(name)["network"]
    after = {**before}
    for label, sites, note in typed:  # all of them, or none
        if note:
            given.tell(note)
        covered = {site: network.entry_for(after, what, site) for site in sites}
        wider = listed([entry for entry in dict.fromkeys(covered.values()) if entry and entry not in sites] or [""])
        if action == "add":
            if all(covered.values()):
                raise KrabiceError(f"Already always {what}: {label}" + (f" (covered by {wider})" if wider else ""))
            after[what] = [*after[what], *(site for site in sites if not covered[site])]
        else:
            if not set(sites) & set(after[what]):
                raise KrabiceError(f"Not in the {what} list: {label}" + (f". Covered by {wider}, remove that instead." if wider else ""))
            after[what] = [site for site in after[what] if site not in sites]
    change_net(name, what, after[what], given)
    given.tell(f"{'Always' if action == 'add' else 'No longer always'} {what} in “{name}”: {listed([label for label, *_ in typed])}")
    if action == "remove":
        for site in dict.fromkeys(site for _, sites, _ in typed for site in sites):
            if wider := network.entry_for(after, what, site):
                given.tell(f"Still {what} through {wider}: {site}")
        return
    new = [site for site in after[what] if site not in before[what]]
    if what == "allowed":
        if both := [site for site in new if network.entry_for(before, "blocked", site)]:
            given.tell(f"Also in the blocked list, which wins: {listed(both)}")
        return
    for needed, why in tools.needed_sites(settings.load(name)).items():
        if any(covers(site, needed) for site in new):
            given.tell(f"Warning: {why} needs {needed}, now blocked")
    # The firewall only knows addresses, and krabice doesn't know those of a site that was open until now.
    names = [site for site in new if not is_address(site)]
    if names and before["internet"] and containers.is_open(name, podman.inspect(name)):
        given.tell(f"Existing connections to {listed(names)} stay open. End them with:\n  krabice {name} restart")
    if names:
        given.tell("\nBlocks by name can be bypassed through a reachable IP address.")


def bundle(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} bundle")
        chosen, known = settings.load_working(name)["software"]["bundles"], bundles.software()
        for title, found in ((f"Bundles in “{name}”", [one for one in known if one.key in chosen]),
                             ("Available bundles", [one for one in known if one.key not in chosen])):
            rows(given, title, [(one.key, one.name, one.contents) for one in found])
        return
    action, usage = given.choose(f"{name} bundle", {"install": "<bundle>", "remove": "<bundle>"})
    key = given.take(usage)
    if action == "remove":
        given.done(usage)
        chosen = bundles.load(key) if key in bundles.keys("bundles") else None
        if key in settings.load(name)["software"]["bundles"] and chosen and chosen.warning:
            if not given.confirm(f"Remove {chosen.name}?\n{chosen.warning}"):
                raise Declined()
        containers.remove_software(name, "bundles", [key])
        given.warn(containers.sync(name))
        given.tell(f"Removed {key} from “{name}”")
        if chosen:
            offer_to_forget(name, chosen, given)
        return
    chosen = load_software(key)
    given.done(usage)
    place = allow_bundle(chosen, given)
    if chosen.own and chosen.script and not chosen.shared:
        given.read(f"The script of {chosen.name}", chosen.script_text)
        if not given.confirm("Run this script as root in the krabice?\nIt can access the krabice's folders and sign-ins."):
            raise Declined()
    later = containers.needs_other_container(name, chosen, place)
    if not containers.add_bundle(name, key, lambda size: given.confirm(f"Install {chosen.name} ({size})?"), allow_servers(name, given), place):
        raise Declined("Nothing installed")
    containers.agree_to_rules(name, chosen.rules)
    containers.newly_closed(name)  # it is asked about below
    given.warn(containers.sync(name))
    given.tell(f"{chosen.name} will be installed at the next start of “{name}”, in a new container" if later else f"Installed {chosen.name} in “{name}”")
    offer_sites(name, chosen, given)


def apt(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} apt")
        rows(given, f"Debian packages in “{name}”", [(package,) for package in settings.load_working(name)["software"]["apt"]])
        return
    action, usage = given.choose(f"{name} apt", {"install": "<package>...", "remove": "<package>..."})
    packages = given.take_all(usage)
    containers.check_packages(packages)
    given.done(usage)
    if action == "install":
        before = settings.load(name)["software"]["apt"]
        if new := [package for package in packages if package not in before]:
            if there := [package for package in packages if package in before]:
                given.tell(f"Already installed in “{name}”: {listed(there)}")
            packages = new
        if not containers.add_packages(name, packages, lambda size: given.confirm(
                f"Install {listed(packages)} ({size})?"), allow_servers(name, given)):
            raise Declined("Nothing installed")
        given.warn(containers.sync(name))
        given.tell(f"Installed {listed(packages)} in “{name}”")
    else:
        containers.remove_software(name, "apt", packages)
        given.warn(containers.sync(name))
        given.tell(f"Removed {listed(packages)} from “{name}”")


def agent(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} agent")
        chosen = settings.load_working(name)["agents"]
        rows(given, f"Agents of “{name}”", [
            (one.key, one.name, "signed in" if one.secret.exists() else "not signed in") for one in bundles.agents() if one.key in chosen])
        return
    action, usage = given.choose(f"{name} agent", {"add": "<agent>", "remove": "<agent>"})
    chosen = load_agent(given.take(usage))
    given.done(usage)
    if action == "add":
        if chosen.rules:
            allow_rules([chosen], given, "Add it?")
        containers.add_agent(name, chosen.key)
        containers.agree_to_rules(name, chosen.rules)
        offer_sign_in(chosen, given)
        containers.newly_closed(name)  # it is asked about below
        given.warn(containers.sync(name))
        given.tell(f"Added {chosen.name} to “{name}”")
        offer_sites(name, chosen, given)
    else:
        containers.remove_agent(name, chosen.key)
        given.warn(containers.sync(name))
        given.tell(f"Removed {chosen.name} from “{name}”. Other krabice stay signed in.")
        offer_to_forget(name, chosen, given)


def backup_count(typed: str) -> int:
    if not typed.isascii() or not typed.isdecimal() or not 1 <= int(typed) <= settings.MOST_BACKUPS:
        raise KrabiceError(f"Invalid number “{typed}”. Use 1 to {settings.MOST_BACKUPS}.")
    return int(typed)


def backup(name: str, given: Input) -> None:
    if not given.words:
        given.done(f"{name} backup")
        values = settings.load_working(name)
        given.tell(f"Git backups of “{name}”: {'on, last ' + str(values['backup_keep']) + ' per project' if values['backup'] else 'off'}")
        found = tools.backups(name, containers.state(name).get("backups", {}))
        for project in dict.fromkeys(one["project"] for one in found):
            rows(given, project, [(ago(one["time"]), size(one["size"]), short(one["file"])) for one in found if one["project"] == project])
        if found:
            given.tell("Restore into a new folder:  git clone <file> <new folder>")
        return
    action, usage = given.choose(f"{name} backup", {"on": "", "off": "", "keep": "<number>"})
    if action == "keep":
        keep = backup_count(given.take(usage))
        given.done(usage)
        settings.load(name)  # a broken file is reported before the question
        if (old := len(tools.too_many_backups(name, keep))) and not given.confirm(
                f"Keep {keep} backup{'s' * (keep > 1)} per project?\nDeletes the {f'{old} oldest' if old > 1 else 'oldest one'} now."):
            raise Declined()
        containers.set_option(name, "backup_keep", keep)
        tools.forget_backups(name, keep)
        given.warn(containers.sync(name))
        given.tell(f"Git backups per project in “{name}”: {keep}")
        return
    given.done(usage)
    containers.set_option(name, "backup", action == "on")
    given.warn(containers.sync(name))
    if action == "on":
        given.warn(containers.back_up(name))
        given.tell(f"Git backups on. Saves commits in writable folders of “{name}” at every start.")
    else:
        given.tell("Git backups off. Existing ones stay.")


ACTIONS = {
    "open": open_krabice, "start": start_krabice, "stop": stop_krabice, "restart": restart, "shell": shell, "edit": edit, "clean": clean,
    "delete": delete, "idle": idle, "memory": memory, "folder": folder, "agent": agent, "bundle": bundle, "apt": apt, "net": net, "port": port,
    "host-port": host_port, "backup": backup,
}


def closest(word: str, choices) -> str:
    found = difflib.get_close_matches(word, choices, 1, 0.5)
    return f" Did you mean “{found[0]}”?" if found else ""


def dispatch(words: list[str], kind: type[Input] = Input) -> None:
    if words[:1] == ["__complete"]:  # asked by the shell, so options in there aren't for us
        print("\n".join(completion.words(words[1:])))
        return
    named = words[:1] == ["--"]  # then the next word is the name of a krabice, also if a command is called the same
    if any(word in ("--help", "-h") for word in words) or words[:1] == ["help"]:
        words = words[named:]
        asked = [word for word in words if not word.startswith("-")]
        if asked[:1] == ["help"] and (len(asked) > 1 or words == ["help"]):
            asked = asked[1:]
        command_help(asked)
        return
    given = kind(["version"] if words == ["--version"] else words)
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
    if first in RESERVED and not named:
        if first == "list":
            given.before = containers.sync_all
        {"list": command_list, "new": command_new, "setup": command_setup, "update": command_update,
         "agents": command_agents, "version": command_version}[first](given)
        return
    names = settings.names()
    if first not in names:
        if first in ACTIONS and given.words and given.words[0] in names:
            raise KrabiceError(f"Name goes first: krabice {given.words[0]} {first}")
        raise KrabiceError(f"Unknown krabice “{first}”.{closest(first, [*names, *RESERVED])} List with: krabice list")
    if not given.words:
        if given.interactive:  # the screen looks at the settings files itself
            from krabice import screen
            screen.run(first)
        else:
            given.before = containers.sync_all
            show_one(first, given)
        return
    action, given.about = given.words.pop(0), first
    if action not in ACTIONS:
        raise KrabiceError(f"Unknown command “{action}”.{closest(action, ACTIONS)} List with: krabice help")
    if action in ("stop", "restart"):
        given.before = lambda: containers.sync_all(ends=first)
    elif action != "delete":
        given.before = containers.sync_all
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
