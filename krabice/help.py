"""The texts of `krabice help` and of `--help` after any command."""

import shutil
import textwrap
from dataclasses import dataclass, field


@dataclass
class Command:
    usage: list[str]            # what to type after “krabice”
    text: str                   # the explanation, one or two sentences
    examples: list[tuple[str, str]] = field(default_factory=list)  # what to type, and what it does


OVERVIEW = """\
A krabice is a container for one project, with T3 Code and AI agents inside.

krabice                     the screen with all krabice
krabice new                 create one
krabice list                all krabice and their status
krabice update              newest versions for all krabice
krabice setup               check this computer and sign in
krabice agents              sign-in | sign-out

krabice <name>              the screen for one krabice
krabice <name> open | start | stop | restart | shell | edit | clean | delete
krabice <name> idle [3h]
krabice <name> memory [4g]
krabice <name> folder       add | remove
krabice <name> agent        add | remove
krabice <name> bundle       install | remove
krabice <name> apt          install | remove
krabice <name> net          internet | computer | local, allowed | blocked
krabice <name> port         add | remove
krabice <name> host-port    add | remove
krabice <name> backup       on | off | keep

About one command:       krabice help <command>
Yes to every question:   --yes"""

GENERAL = {
    "": Command([""], "Opens the screen with all krabice."),
    "new": Command(
        ["new [name] [folder]"], "Creates a krabice. It asks for what is missing, and every question has a suggestion.",
        [("new website ~/code/website", "")]),
    "list": Command(["list"], "Shows all krabice with their status, memory, disk space and address."),
    "update": Command(
        ["update [--keep-old]"],
        "Gets the newest Debian packages, agents and tools, and recreates every krabice with them. Conversations and home folders "
        "stay. Changes made in a root shell are lost. With --keep-old, the old version stays on the disk."),
    "setup": Command(["setup"], "Checks whether this computer has everything krabice needs, and signs in to agents."),
    "agents": Command(
        ["agents", "agents sign-in <agent>", "agents sign-out <agent>"], "Your sign-ins, which count for all krabice.",
        [("agents sign-in claude", "")]),
    "help": Command(["help [command]"], "Shows all commands, or explains one. --help after a command does the same."),
}

ONE = {
    "": Command(["<name>"], "Opens the screen for one krabice."),
    "open": Command(
        ["<name> open [--sign-in]"],
        "Starts the krabice if needed, and opens T3 in your browser. --sign-in opens no browser, and gives a new sign-in link for one of your choice."),
    "start": Command(["<name> start"], "Starts it without opening a browser."),
    "stop": Command(["<name> stop"], "Stops it and frees its memory. Conversations and files stay."),
    "restart": Command(
        ["<name> restart"], "Stops and starts it. If a changed setting needs a new container, it says so and asks first."),
    "shell": Command(["<name> shell"], "Opens a root shell inside. What you install there is lost when the krabice is recreated."),
    "edit": Command(["<name> edit"], "Opens its settings file in $EDITOR, then checks and applies your changes."),
    "clean": Command(
        ["<name> clean"], "Deletes T3's copies of your project whose work is merged. Copies with uncommitted changes always stay."),
    "delete": Command(["<name> delete"], "Deletes the krabice and its conversations. Your project folders and Git backups stay."),
    "idle": Command(
        ["<name> idle", "<name> idle <time>"],
        "How long it may be unused before it stops by itself. A working agent or an open T3 page counts as use.",
        [("<name> idle 1h30m", ""), ("<name> idle never", "")]),
    "memory": Command(
        ["<name> memory", "<name> memory <limit>"],
        "How much memory it may use. At the limit, a program in it is ended, and your computer keeps working.",
        [("<name> memory 4g", ""), ("<name> memory unlimited", "")]),
    "folder": Command(
        ["<name> folder", "<name> folder add <folder> [--read-only]", "<name> folder remove <folder>"],
        "The folders of your computer that the agents see. Removing one here doesn't delete it."),
    "agent": Command(
        ["<name> agent", "<name> agent add <agent>", "<name> agent remove <agent>"], "The agents this krabice may use.",
        [("<name> agent add claude", "")]),
    "bundle": Command(
        ["<name> bundle", "<name> bundle install <bundle>", "<name> bundle remove <bundle>"],
        "Ready-made sets of software. Without more words you see all of them.",
        [("<name> bundle install latex", "")]),
    "apt": Command(
        ["<name> apt", "<name> apt install <package>...", "<name> apt remove <package>..."], "Single packages from Debian.",
        [("<name> apt install gnuplot figlet", "")]),
    "net": Command(
        ["<name> net", "<name> net internet|computer|local on|off", "<name> net allowed|blocked add|remove <site>..."],
        "What networks are reachable. “blocked” always wins. Both lists take sites and IPv4 ranges. "
        "With the internet off, agents and bundles work only if you allow them.",
        [("<name> net allowed add claude", "all sites that Claude Code needs"),
         ("<name> net allowed add 192.168.1.20", "only this device")]),
    "port": Command(
        ["<name> port", "<name> port add <port> [--as <port>] [--network]", "<name> port remove <port>"],
        "Opens a web server in the krabice on your computer.",
        [("<name> port add 5173", "at http://localhost:5173"),
         ("<name> port add 5173 --as 8080", "at http://localhost:8080"),
         ("<name> port add 5173 --network", "also for your phone, until the krabice stops")]),
    "host-port": Command(
        ["<name> host-port", "<name> host-port add <port>", "<name> host-port remove <port>"],
        "Lets it use a service on your computer that listens only on 127.0.0.1, such as a database.",
        [("<name> host-port add 5432", "")]),
    "backup": Command(
        ["<name> backup", "<name> backup on|off", "<name> backup keep <number>"],
        "Saves all commits of your projects at every start, and keeps the last five or the number you choose. "
        "Without more words it lists them."),
}


def overview() -> str:
    return OVERVIEW


def about(word: str) -> str:
    """Everything about one command. Empty if there is no such command."""
    command = word and (GENERAL.get(word) or ONE.get(word))
    if not command:
        return ""
    width = min(shutil.get_terminal_size().columns, 80)
    lines = [f"krabice {usage}" for usage in command.usage] + ["", textwrap.fill(command.text, width)]
    if command.examples:
        room = max(len(typed) for typed, _ in command.examples)
        lines += ["", "For example:"] + [f"  krabice {typed:{room}}   {does}".rstrip() for typed, does in command.examples]
    return "\n".join(lines)
