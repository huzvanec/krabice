"""The settings file of a krabice: reading, checking and changing it."""

import copy
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError

from krabice.common import CONFIG, PACKAGE, KrabiceError, data_folder, expand, settings_file, short, write_file
from krabice.network import T3_PORT
from krabice.sites import parse_site

VERSION = 1
MOST_BACKUPS = 50
SHORTEST_IDLE = 5 * 60
GB = 2**30
COMPUTER_MEMORY = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
UNLIMITED = 2**60  # Podman ignores 0 for a container that already has a limit


def usual_memory(computer: int) -> str:
    """Three quarters of the computer's memory in whole GB, from 1 to 8."""
    return f"{max(1, min(8, computer * 3 // 4 // GB))}g"


DEFAULTS = {
    "version": VERSION,
    "idle": "1h",
    "memory": usual_memory(COMPUTER_MEMORY),
    "backup": False,
    "backup_keep": 5,
    "agents": ["claude"],
    "t3": {"name": "", "theme": "", "port": 0},
    "git": {"name": "", "email": ""},
    "network": {"internet": True, "computer": False, "local": False, "allowed": [], "blocked": [], "host_ports": []},
    "software": {"bundles": ["python"], "apt": [], "folders": {}},
    "folders": [],
    "ports": [],
}
COMMENTS = {
    "network.internet": "all public addresses",
    "network.computer": "this computer, at 169.254.1.2",
    "network.local": "router, printer and other devices",
    "network.allowed": "always, whatever is true or false above",
    "network.blocked": "always, this wins over everything",
    "network.host_ports": "services that listen only on this computer's 127.0.0.1, such as 5432",
}
ENTRIES = {
    "folders": {"path": "", "access": "write"},
    "ports": {"krabice": 0, "computer": 0},
}
CHOICES = {"folders.access": ("write", "read")}
RENAMED = {"ocr": "conversion"}  # bundles that had another name in an older version
NUMBERS = ("network.host_ports",)  # lists of numbers, all others are lists of texts
KINDS = {bool: "true or false", str: "text in quotes", int: "a whole number", list: "a list", dict: "a section"}


def idle_seconds(text: str) -> int:
    """How long a krabice may be idle. 0 means it never stops by itself."""
    typed = re.sub(r"\s", "", text.lower())
    if typed == "never":
        return 0
    found = typed and (re.fullmatch(r"(?:(\d{1,3})h)?(?:(\d{1,4})m)?", typed) or re.fullmatch(r"(\d{1,3}):([0-5]\d)", typed))
    if not found:
        raise KrabiceError(f"“{text}” isn't a time. Write it like 45m, 2h, 1h30m or 1:30, or write never.")
    seconds = int(found[1] or 0) * 3600 + int(found[2] or 0) * 60
    if seconds < SHORTEST_IDLE:
        raise KrabiceError(f"“{text}” is too short. The shortest time is {SHORTEST_IDLE // 60} minutes.")
    return seconds


def idle_text(text: str, short: bool = False) -> str:
    """The same time for reading: “1 hour 30 minutes”, or for the settings file: “1h30m”."""
    hours, minutes = divmod(idle_seconds(text) // 60, 60)
    if not hours and not minutes:
        return "never"
    if short:
        return f"{hours}h" * bool(hours) + f"{minutes}m" * bool(minutes)
    return " ".join(f"{number} {word}{'s' * (number > 1)}" for number, word in ((hours, "hour"), (minutes, "minute")) if number)


def _memory(text: str) -> tuple[float, str]:
    typed = re.sub(r"\s", "", text.lower()).replace(",", ".")
    if typed == "unlimited":
        return 0, ""
    found = re.fullmatch(r"(\d{1,5}(?:\.\d)?)([gm])b?", typed)
    if not found:
        raise KrabiceError(f"“{text}” isn't an amount of memory. Write it like 4g, 1.5g or 1500m, or write unlimited.")
    number, unit = float(found[1]), found[2]
    if number * (GB if unit == "g" else 2**20) < GB:
        raise KrabiceError(f"“{text}” is too little. T3 and an agent need at least 1 GB.")
    return (number / 1024, "g") if unit == "m" and number % 1024 == 0 else (number, unit)


def memory_bytes(text: str) -> int:
    """How much memory a krabice may use."""
    number, unit = _memory(text)
    return int(number * (GB if unit == "g" else 2**20)) if unit else UNLIMITED


def memory_text(text: str, short: bool = False) -> str:
    """The same amount for reading: “4 GB”, or for the settings file: “4g”."""
    number, unit = _memory(text)
    return "unlimited" if not unit else f"{number:g}{unit}" if short else f"{number:g} {unit.upper()}B"


@dataclass
class Settings:
    name: str
    values: dict
    warnings: list[str] = field(default_factory=list)

    def __getitem__(self, key):
        return self.values[key]

    @property
    def folders(self) -> list[dict]:
        """Folders with full paths, parents before the folders inside them."""
        found = [
            {"path": str(expand(entry["path"])), "readonly": entry["access"] == "read"}
            for entry in self.values["folders"]
        ]
        return sorted(found, key=lambda entry: Path(entry["path"]).parts)


def check(document, where: str) -> tuple[dict, list[str]]:
    """Fill in defaults and refuse wrong values. Unknown options are only warned about."""
    given = document.unwrap() if hasattr(document, "unwrap") else document
    warnings: list[str] = []

    def fail(option, problem):
        raise KrabiceError(f"{where}, option “{option}”: {problem}")

    def value(option, given_value, default):
        kind = type(default)
        if type(given_value) is not kind:
            fail(option, f"this must be {KINDS[kind]}.")
        if option in CHOICES and given_value not in CHOICES[option]:
            fail(option, f"“{given_value}” isn't possible. Choose one of: {', '.join(CHOICES[option])}.")
        if kind is str and any(ord(letter) < 32 or ord(letter) == 127 for letter in given_value):
            fail(option, "line breaks and control characters aren't allowed.")
        if kind is list:
            for item in given_value:
                value(option, item, 0 if option in NUMBERS else "")
        return given_value

    def section(prefix, given_section, defaults):
        result = copy.deepcopy(defaults)
        for key, given_value in given_section.items():
            option = f"{prefix}{key}"
            if key not in defaults:
                warnings.append(f"{where}: the option “{option}” is unknown and has no effect.")
            elif option in ENTRIES:
                if not isinstance(given_value, list) or not all(isinstance(e, dict) for e in given_value):
                    fail(option, f"write each entry as its own [[{option}]] section.")
                result[key] = [section(f"{option}.", entry, ENTRIES[option]) for entry in given_value]
            elif option == "software.folders":  # any bundle may have an entry here
                if not isinstance(given_value, dict):
                    fail(option, "this must be a section.")
                result[key] = {name: value(option, path, "") for name, path in given_value.items()}
            elif isinstance(defaults[key], dict):
                if not isinstance(given_value, dict):
                    fail(option, "this must be a section.")
                result[key] = section(f"{option}.", given_value, defaults[key])
            else:
                result[key] = value(option, given_value, defaults[key])
        return result

    result = section("", given, DEFAULTS)
    if result["version"] > VERSION:
        fail("version", "this file was made by a newer version of krabice. Update krabice first.")

    for option, read_value in (("idle", idle_seconds), ("memory", memory_bytes)):
        try:
            read_value(result[option])
        except KrabiceError as error:
            fail(option, str(error))

    if not 1 <= result["backup_keep"] <= MOST_BACKUPS:
        fail("backup_keep", f"this must be a number from 1 to {MOST_BACKUPS}.")

    for option in ("allowed", "blocked"):
        entries = []
        for entry in result["network"][option]:
            try:
                parsed, _ = parse_site(entry)
            except KrabiceError as error:
                fail(f"network.{option}", str(error))
            if parsed not in entries:
                entries.append(parsed)
        result["network"][option] = entries

    for package in result["software"]["apt"]:
        if not PACKAGE.fullmatch(package):
            fail("software.apt", f"“{package}” isn't a Debian package name.")

    result["software"]["bundles"] = list(dict.fromkeys(
        key if (CONFIG / "bundles" / key).exists() else RENAMED.get(key, key)  # the owner may have an own one with the old name
        for key in result["software"]["bundles"]))

    paths = set()
    for entry in result["folders"]:
        path = expand(entry["path"])
        if not path.is_absolute() or ".." in path.parts:
            fail("folders.path", f"“{entry['path']}” must start with / or ~/ and can't contain “..”.")
        if path in paths:
            fail("folders.path", f"“{entry['path']}” is listed twice.")
        paths.add(path)

    for port in result["network"]["host_ports"]:
        if not 1 <= port <= 65535:
            fail("network.host_ports", f"{port} isn't a port number from 1 to 65535.")
        if port == result["t3"]["port"]:
            fail("network.host_ports", f"{port} is the port of T3's own page, which agents must not reach.")
    result["network"]["host_ports"] = list(dict.fromkeys(result["network"]["host_ports"]))

    computer, inside = set(), set()
    for entry in result["ports"]:
        for side in ("krabice", "computer"):
            if not 1 <= entry[side] <= 65535:
                fail(f"ports.{side}", "this must be a port number from 1 to 65535.")
        if entry["krabice"] == T3_PORT:
            fail("ports.krabice", f"{T3_PORT} is T3's own page, which is open already.")
        if entry["krabice"] in inside:
            fail("ports.krabice", f"port {entry['krabice']} is listed twice.")
        inside.add(entry["krabice"])
        if entry["computer"] < 1024:
            fail("ports.computer", "ports below 1024 are reserved. Use 1024 or higher.")
        if entry["computer"] in computer:
            fail("ports.computer", f"port {entry['computer']} is listed twice.")
        computer.add(entry["computer"])
    if result["t3"]["port"] and not 1024 <= result["t3"]["port"] <= 65535:
        fail("t3.port", "this must be a port number from 1024 to 65535.")
    if result["t3"]["port"] in computer:
        fail("ports.computer", f"port {result['t3']['port']} is already used by this krabice's T3 page.")
    return result, warnings


def parse(text: str, where: str):
    try:
        return tomlkit.parse(text)
    except TOMLKitError as error:
        raise KrabiceError(f"{where} isn't valid: {error}") from None


def read(path: Path):
    try:
        return parse(path.read_text(), short(path))
    except UnicodeDecodeError:
        raise KrabiceError(f"{short(path)} isn't a text file.") from None


def names() -> list[str]:
    folder = CONFIG / "krabice"
    return sorted(path.stem for path in folder.glob("*.toml") if not path.name.startswith("."))


def load(name: str) -> Settings:
    """The settings as they are in the file. Raises KrabiceError if the file is bad."""
    path = settings_file(name)
    values, warnings = check(read(path), short(path))
    if not values["t3"]["port"]:
        raise KrabiceError(f"{short(path)}, option “t3.port”: it is missing. Krabice use ports from 4101 up.")
    values["t3"]["name"] = values["t3"]["name"] or name
    return Settings(name, values, warnings)


def _last_good(name: str) -> Path:
    return data_folder(name) / "last-good.toml"


def remember(name: str) -> None:
    """Keep a copy of settings that work, for when the file gets broken later."""
    write_file(_last_good(name), settings_file(name).read_text(), f"Keep a copy of the working settings of “{name}”")


def still_working(name: str, error: Exception) -> str:
    """The same words everywhere, so the owner doesn't read them twice."""
    return f"{error}\n  The last working settings stay in use. Change them with: krabice {name} edit"


def load_working(name: str) -> Settings:
    """The settings, or the last working ones together with a warning."""
    try:
        return load(name)
    except KrabiceError as error:
        try:
            values, _ = check(read(_last_good(name)), "last working settings")
        except (KrabiceError, OSError):
            raise error from None
        values["t3"]["name"] = values["t3"]["name"] or name
        return Settings(name, values, [still_working(name, error)])


def defaults() -> dict:
    """Defaults for new krabice, from config.toml."""
    path = CONFIG / "config.toml"
    values, _ = check(read(path) if path.exists() else {}, short(path))
    return values


def change(name: str, edit) -> Settings:
    """Let `edit` change the document, check the result, then save it. Comments survive."""
    load(name)  # never edit a file that is already broken
    path = settings_file(name)
    document = read(path)
    edit(document)
    text = tomlkit.dumps(document)
    check(parse(text, short(path)), short(path))
    write_file(path, text, f"Save the settings of “{name}”")
    return load(name)


def set_option(document, dotted: str, new_value) -> None:
    *sections, key = dotted.split(".")
    for section in sections:
        if section not in document:
            document[section] = tomlkit.table()
        document = document[section]
    document[key] = new_value


def add_entry(document, kind: str, entry: dict) -> None:
    if not document.get(kind):
        document.pop(kind, None)
        document[kind] = tomlkit.aot()
    if isinstance(document[kind], tomlkit.items.AoT):
        table = tomlkit.table()
        table.update(entry)
    else:  # written by hand as one list
        table = tomlkit.inline_table()
        table.update(entry)
    document[kind].append(table)


def remove_entry(document, kind: str, matches) -> None:
    for index in reversed(range(len(document[kind]))):
        if matches(document[kind][index]):
            del document[kind][index]
    if not len(document[kind]):
        del document[kind]


def new_document(values: dict) -> str:
    """The text of a fresh settings file."""
    document = tomlkit.document()
    document["version"] = VERSION
    document["idle"] = values["idle"]
    document["idle"].comment("such as 45m, 1h30m or never")
    document["memory"] = values["memory"]
    document["memory"].comment("the most it may use, such as 4g, 1500m or unlimited")
    backup = tomlkit.item(values["backup"])
    backup.comment("true saves the commits of your projects at every start")
    document["backup"] = backup
    document["backup_keep"] = values["backup_keep"]
    document["backup_keep"].comment("how many backups stay for each project")
    document["agents"] = values["agents"]
    for section in ("t3", "git", "network", "software"):
        table = tomlkit.table()
        for key, value in values[section].items():
            if value != {}:
                item = tomlkit.item(value)
                if comment := COMMENTS.get(f"{section}.{key}"):
                    item.comment(comment)
                table[key] = item
        document[section] = table
    for kind in ("folders", "ports"):
        for entry in values[kind]:
            add_entry(document, kind, entry)
    return tomlkit.dumps(document)
