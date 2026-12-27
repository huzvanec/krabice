"""The texts of `krabice help` and of `--help` after any command."""

import shutil
import textwrap
from dataclasses import dataclass, field

WHAT = """\
A krabice (Czech for “box”) is a container for one project, with T3 Code and AI agents inside.
The agents can work there without asking you each time, because they can't reach your other files."""


@dataclass
class Command:
    usage: list[str]            # what to type after “krabice”
    short: str                  # one line for the list of all commands
    text: str                   # the explanation for somebody new
    examples: list[tuple[str, str]] = field(default_factory=list)  # what to type, and what it does


GENERAL = {
    "": Command(
        [""], "the screen with all krabice", "Opens the screen. Everything on it is also a command."),
    "new": Command(
        ["new [name] [folder]"], "create a krabice for a project",
        "Asks a few questions, such as which folder the agents may work in. Every question has a suggestion, so\n"
        "pressing Enter each time gives a krabice that works. Nothing in your project folder is changed.",
        [("new", "asks everything, and suggests the folder you are in"),
         ("new website ~/code/website", "suggests this name and this folder")]),
    "list": Command(
        ["list"], "all krabice with their status, printed here",
        "Shows for each krabice whether it runs, how much memory and disk space it uses, and the address of T3."),
    "update": Command(
        ["update [--keep-old]"], "bring all krabice up to date",
        "Loads Debian's current packages and the newest agents, and gives every krabice a new container. Those that\n"
        "run are restarted. Conversations and settings are backed up first and stay. If T3 doesn't start in a new\n"
        "container, that krabice goes back to its old one.",
        [("update", "update everything"),
         ("update --keep-old", "don't delete the old version from the disk")]),
    "setup": Command(
        ["setup"], "check this computer, sign in, create the first krabice",
        "Checks whether everything krabice needs is installed, and says what to do if not. Then you can sign in to\n"
        "agents and create a krabice. You can run it again at any time, but you don't have to: the other commands do\n"
        "everything they need by themselves."),
    "agents": Command(
        ["agents", "agents sign-in <agent>", "agents sign-out <agent>"], "your sign-ins for agents such as Claude Code",
        "You sign in to an agent once, for all krabice. Each krabice then has a tick that says whether it may use this\n"
        "agent. Without more words this lists the agents, whether you are signed in, and which krabice may use them.",
        [("agents sign-in claude", "sign in, or switch to another account"),
         ("agents sign-out claude", "forget the sign-in")]),
    "completion": Command(
        ["completion bash"], "let the Tab key complete krabice commands",
        "Prints a small script for bash. Load it from your ~/.bashrc, and the Tab key completes commands, names,\n"
        "tools and options.",
        [('completion bash >> ~/.bashrc', "add it for all new terminals")]),
    "help": Command(
        ["help [command]"], "this list, or everything about one command",
        "Adding --help to any command does the same.",
        [("help net", "explains the network settings")]),
}

ONE = {
    "": Command(
        ["<name>"], "the screen for this krabice", "Opens the screen with the settings of one krabice."),
    "open": Command(
        ["<name> open [--sign-in]"], "start it, and open T3 in your browser",
        "Starts the krabice if it isn't running, and shows T3 in your browser.\n\n"
        "T3 only lets in browsers it knows. The first time, krabice adds a sign-in link that works once, within five\n"
        "minutes. After that, this browser stays signed in for this krabice. With --sign-in you get a new link, for\n"
        "another browser, or if you deleted your cookies.",
        [("<name> open", "start it, and show T3"),
         ("<name> open --sign-in", "show T3 in a browser that isn't signed in yet")]),
    "stop": Command(
        ["<name> stop"], "stop it and free its memory",
        "Everything stays stored: conversations, settings and your project. If an agent is working, krabice asks first."),
    "shell": Command(
        ["<name> shell"], "a terminal inside, as its administrator",
        "For looking around or trying something. You are the administrator of this krabice, not of your computer.\n"
        "Programs you install here are gone after the next update. Use “install” for those that should stay."),
    "edit": Command(
        ["<name> edit"], "open its settings file in your text editor",
        "All settings of a krabice are in one text file. This opens it in the editor from the variable EDITOR, or in\n"
        "nano. After you close the editor, krabice checks the file and applies the changes."),
    "delete": Command(
        ["<name> delete"], "delete it. Your project folders stay",
        "Deletes the container, T3's conversations and the settings of this krabice. It first lists work that agents\n"
        "didn't finish, and asks. Your project folders are never deleted, and backups of your commits stay too."),
    "clean": Command(
        ["<name> clean"], "delete T3's project copies that are merged",
        "T3 can give a conversation its own copy of your project, so that several agents don't get in each other's\n"
        "way. When the work is merged, that copy still takes up space. This deletes such copies. The branch, its\n"
        "commits and the conversation stay. Copies with changes that aren't committed are never deleted.\n\n"
        "Files that Git ignores, such as .env, are only in that copy. You see them first and decide. With --yes, a\n"
        "copy that has such files stays."),
    "idle": Command(
        ["<name> idle <time>"], "when it stops by itself",
        "A krabice that nobody uses stops by itself and frees its memory, at first after one hour. It counts as used\n"
        "while an agent works or waits for your answer, T3 is open in a browser, something is connected to an opened\n"
        "port, or T3 has an active scheduled task. The shortest time is 5 minutes.",
        [("<name> idle 45m", "after 45 minutes without use"),
         ("<name> idle 1h30m", "after one and a half hours. 1:30 means the same"),
         ("<name> idle never", "it only stops when you stop it")]),
    "folder": Command(
        ["<name> folder add <folder> [--read-only]", "<name> folder remove <folder>"], "which folders of your computer it can see",
        "The agents see only the folders you add here, at the same place as on your computer. Without --read-only\n"
        "they can change and delete everything in them. Removing a folder here never deletes it.",
        [("<name> folder add ~/code/docs --read-only", "the agents can read it, but not change it"),
         ("<name> folder remove ~/code/docs", "the agents don't see it any more")]),
    "agent": Command(
        ["<name> agent add <agent>", "<name> agent remove <agent>"], "which agents it may use",
        "You sign in to an agent once, for all krabice. This only says whether this krabice may use it. If you\n"
        "aren't signed in yet, krabice asks.",
        [("<name> agent add claude", "this krabice may use Claude Code"),
         ("<name> agent remove claude", "it may not. You stay signed in for the others")]),
    "install": Command(
        ["<name> install template <name of the tool>", "<name> install apt <Debian package>"], "add a tool",
        "Agents can't install programs themselves, so you decide what they get. A template is a ready-made set, such\n"
        "as latex or playwright. Everything else comes from Debian, by the name of its package. krabice shows the\n"
        "size and asks first.\n\n"
        "You can write your own templates, in ~/.config/krabice/templates. README.md explains how.",
        [("<name> install template latex", "a small LaTeX"),
         ("<name> install apt gnuplot", "the Debian package gnuplot")]),
    "remove": Command(
        ["<name> remove template <name of the tool>", "<name> remove apt <Debian package>"], "remove a tool",
        "The tool is gone after the next stop and open, because the krabice then gets a new container without it.",
        [("<name> remove apt gnuplot", "remove the Debian package gnuplot")]),
    "port": Command(
        ["<name> port add <number> [--as <number>] [--network]", "<name> port remove <number>"], "open a web server from inside in your browser",
        "When an agent starts a web server, such as a development server, only the krabice itself can reach it. This\n"
        "makes it available on your computer. A small helper passes the traffic along while the krabice runs. You\n"
        "can see all helpers with: systemctl --user list-units 'krabice-*'\n\n"
        "With --network, other devices in your network can open it too, such as your phone. That ends when the krabice\n"
        "stops, or when you repeat the command without --network. It is never possible for T3's own page.",
        [("<name> port add 5173", "port 5173 inside is then at http://localhost:5173"),
         ("<name> port add 5173 --as 8080", "the same port, at http://localhost:8080"),
         ("<name> port add 5173 --network", "also for your phone, until the krabice stops")]),
    "net": Command(
        ["<name> net internet|computer|home on|off", "<name> net allowed|blocked add|remove <site>", "<name> net computer-port add|remove <number>"], "what it can reach in the network",
        "Three ticks say what this krabice can reach. “internet” is all public addresses, and is on at first.\n"
        "“computer” is servers on your own computer. “home” is your router, printer and other devices.\n\n"
        "Two lists make exceptions, with sites, IPv4 addresses and ranges. What is always blocked wins, then what is\n"
        "always allowed, then the ticks. A site covers its subdomains. With all three off, only the allowed list and\n"
        "what the chosen agents and tools need stay open.\n\n"
        "Many databases listen only on 127.0.0.1 of your computer, where even “computer” doesn't reach. Allow such a\n"
        "server by its port with “computer-port”. Programs inside then find it at localhost, as on your computer.\n\n"
        "Blocking a name isn't watertight, because a program that already knows the address still gets through.\n"
        "Blocking a range is.",
        [("<name> net home on", "allow your router, printer and other devices"),
         ("<name> net allowed add 192.168.1.20", "allow only this device, without the rest of your home network"),
         ("<name> net blocked add example.com", "never example.com or its subdomains"),
         ("<name> net computer-port add 5432", "allow a database on your computer")]),
}


def wrap(text: str) -> str:
    """Fit the paragraphs to the terminal."""
    width = min(shutil.get_terminal_size().columns, 100)
    return "\n\n".join(textwrap.fill(" ".join(part.split()), width) for part in text.split("\n\n"))


def overview() -> str:
    lines = [wrap(WHAT), "", "Usage:"]
    lines += _table([("krabice " + command.usage[0].partition(" ")[0], command.short) for command in GENERAL.values()])
    lines += ["", "For one krabice, its name comes first:"]
    lines += _table([(f"krabice <name> {action}".rstrip(), command.short) for action, command in ONE.items()])
    lines += ["", "Everything about one command:  krabice <name> net --help",
              "Answer every question with yes:  --yes"]
    return "\n".join(lines)


def _table(rows: list[tuple[str, str]]) -> list[str]:
    width = max(len(left) for left, _ in rows) + 3
    return [f"  {left:{width}}{right}".rstrip() for left, right in rows]


def about(word: str) -> str:
    """Everything about one command. Empty if there is no such command."""
    command = word and (GENERAL.get(word) or ONE.get(word))
    if not command:
        return ""
    lines = [f"krabice {usage}" for usage in command.usage] + ["", wrap(command.text)]
    if command.examples:
        lines += ["", "Examples:"]
        for typed, does in command.examples:
            lines += [f"  krabice {typed}", f"      {does}"]
    return "\n".join(lines)
