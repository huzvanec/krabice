"""Completing commands with the Tab key."""

from krabice import help, network, settings, templates
from krabice.common import KrabiceError

# The shell asks `krabice completion words …` for the words that fit. “<folder>” lets it complete folders itself.
BASH = """\
# Completes krabice commands with the Tab key
_krabice() {
    local IFS=$'\\n' program=${1/#\\~/$HOME}
    COMPREPLY=($("$program" completion words "${COMP_WORDS[@]:1:COMP_CWORD}" 2>/dev/null))
    if [[ ${COMPREPLY[0]} == "<folder>" ]]; then
        compopt -o filenames
        COMPREPLY=($(compgen -d -- "$2"))
    fi
}
complete -F _krabice krabice"""

FOLDER = ["<folder>"]


def words(typed: list[str]) -> list[str]:
    """What fits for the last word, which may be incomplete."""
    *before, last = typed or [""]
    given = [word for word in before if not word.startswith("--")]
    try:
        found = _fitting(given, last.startswith("-"))
    except KrabiceError:  # such as a broken settings file
        return []
    return found if found == FOLDER else [word for word in found if word.startswith(last) and word not in before]


def _fitting(given: list[str], options: bool) -> list[str]:
    names = settings.names()
    if not given:
        return ["--help"] if options else [*names, *filter(None, help.GENERAL)]
    first, *rest = given
    if first not in names:
        if options:
            return {"update": ["--keep-old", "--yes"]}.get(first, []) + ["--help"]
        return {("help", 0): [word for word in (*help.GENERAL, *help.ONE) if word], ("completion", 0): ["bash"], ("agents", 0): ["sign-in", "sign-out"],
                ("agents", 1): [template.key for template in templates.agents()],
                ("new", 1): FOLDER}.get((first, len(rest)), [])
    if not rest:
        return ["--help"] if options else [action for action in help.ONE if action]
    action, *rest = rest
    if options:
        return {"open": ["--sign-in"], "folder": ["--read-only"], "delete": ["--yes"], "install": ["--yes"],
                "stop": ["--yes"], "port": ["--as", "--network"]}.get(action, []) + ["--help"]
    return _for_action(action, rest, settings.load_working(first))


def _for_action(action: str, rest: list[str], values: settings.Settings) -> list[str]:
    adding = rest[:1] == ["add"]
    match action, len(rest):
        case "idle", 0:
            return ["30m", "1h", "2h", "3h", "12h", "never"]
        case ("folder" | "port" | "agent"), 0:
            return ["add", "remove"]
        case "folder", 1:
            return FOLDER if adding else [folder["path"] for folder in values.folders]
        case "port", 1:
            return [] if adding else [str(entry["krabice"]) for entry in values["ports"]]
        case ("install" | "remove"), 0:
            return ["template", "apt"]
        case "install", 1 if rest == ["template"]:
            return [tool.key for tool in templates.tools() if tool.key not in values["tools"]["templates"]]
        case "remove", 1 if rest[0] in ("template", "apt"):
            return values["tools"]["templates" if rest == ["template"] else "apt"]
        case "agent", 1:
            return [agent.key for agent in templates.agents() if (agent.key in values["agents"]) != adding]
        case "net", 0:
            return [*network.TICKS, "allowed", "blocked", "computer-port"]
        case "net", 1:
            return ["on", "off"] if rest[0] in network.TICKS else ["add", "remove"]
        case "net", 2 if rest == ["computer-port", "remove"]:
            return [str(port) for port in values["network"]["computer_ports"]]
        case "net", 2 if rest[1] == "remove" and rest[0] in ("allowed", "blocked"):
            return values["network"][rest[0]]
    return []
