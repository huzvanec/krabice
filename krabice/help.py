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
krabice version             version and paths

krabice <name>              the screen for one krabice
krabice <name> open | start | stop | restart | shell | edit | clean | delete
krabice <name> idle [3h] | memory [4g]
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
    "": Command([""], "Open the screen with all krabice."),
    "new": Command(
        ["new [name] [folder]"], "Create a krabice. Asks for missing values, with suggestions.",
        [("new website ~/code/website", "")]),
    "list": Command(["list"], "List all krabice with status, memory, disk space and address."),
    "update": Command(
        ["update [--keep-old]"],
        "Update Debian packages, agents and tools, and recreate every krabice. Conversations and home folders stay, changes from a "
        "root shell are lost. --keep-old keeps the old version on the disk."),
    "setup": Command(["setup"], "Check the requirements of krabice and sign in to agents."),
    "agents": Command(
        ["agents", "agents sign-in <agent>", "agents sign-out <agent>"], "List or change sign-ins. Shared by all krabice.",
        [("agents sign-in claude", "")]),
    "version": Command(["version", "--version"], "Show the version and the paths of the binary, config and data."),
    "help": Command(["help [command]"], "Show all commands, or help for one. Same as --help after a command."),
}

ONE = {
    "": Command(["<name>"], "Open the screen of one krabice."),
    "open": Command(
        ["<name> open [--sign-in]"],
        "Start if needed and open T3 in your browser. --sign-in gives a sign-in link for another browser instead."),
    "start": Command(["<name> start"], "Start without opening a browser."),
    "stop": Command(["<name> stop"], "Stop and free the memory. Conversations and files stay."),
    "restart": Command(
        ["<name> restart"], "Stop and start again. Asks before creating a new container."),
    "shell": Command(["<name> shell"], "Open a root shell inside. Software installed there is lost when the krabice is recreated."),
    "edit": Command(["<name> edit"], "Edit the settings file in $EDITOR, then check and apply it."),
    "clean": Command(
        ["<name> clean"], "Delete T3's merged project copies. Copies with uncommitted changes stay."),
    "delete": Command(["<name> delete"], "Delete the krabice and its conversations. Project folders and Git backups stay."),
    "idle": Command(
        ["<name> idle", "<name> idle <time>"],
        "Show or set the idle time before it stops. A working agent or an open T3 page counts as use.",
        [("<name> idle 1h30m", ""), ("<name> idle never", "")]),
    "memory": Command(
        ["<name> memory", "<name> memory <limit>"],
        "Show or set the memory limit. At the limit, a program inside is ended.",
        [("<name> memory 4g", ""), ("<name> memory unlimited", "")]),
    "folder": Command(
        ["<name> folder", "<name> folder add <folder> [--read-only]", "<name> folder remove <folder>"],
        "List, add or remove mounted folders. Removing one doesn't delete it."),
    "agent": Command(
        ["<name> agent", "<name> agent add <agent>", "<name> agent remove <agent>"], "List, add or remove agents.",
        [("<name> agent add claude", "")]),
    "bundle": Command(
        ["<name> bundle", "<name> bundle install <bundle>", "<name> bundle remove <bundle>"],
        "List, install or remove ready-made sets of software.",
        [("<name> bundle install latex", "")]),
    "apt": Command(
        ["<name> apt", "<name> apt install <package>...", "<name> apt remove <package>..."], "List, install or remove Debian packages.",
        [("<name> apt install gnuplot figlet", "")]),
    "net": Command(
        ["<name> net", "<name> net internet|computer|local on|off", "<name> net allowed|blocked add|remove <site>..."],
        "Show or change reachable networks. Lists take sites and IPv4 ranges, “blocked” always wins. "
        "With the internet off, allow the sites of agents and bundles.",
        [("<name> net allowed add claude", "all sites that Claude Code needs"),
         ("<name> net allowed add 192.168.1.20", "only this device")]),
    "port": Command(
        ["<name> port", "<name> port add <port> [--as <port>] [--network]", "<name> port remove <port>"],
        "List, open or close ports of web servers in the krabice.",
        [("<name> port add 5173", "at http://localhost:5173"),
         ("<name> port add 5173 --as 8080", "at http://localhost:8080"),
         ("<name> port add 5173 --network", "also for your phone, until the krabice stops")]),
    "host-port": Command(
        ["<name> host-port", "<name> host-port add <port>", "<name> host-port remove <port>"],
        "List, add or remove access to services on your computer that listen only on 127.0.0.1, such as databases.",
        [("<name> host-port add 5432", "")]),
    "backup": Command(
        ["<name> backup", "<name> backup on|off", "<name> backup keep <number>"],
        "List or change Git backups. Saves all commits at every start and keeps the last five, or the number you choose."),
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
