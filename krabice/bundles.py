"""Descriptions of what can be added to a krabice: bundles of software, and agents, which are bundles with a
sign-in. This file reads them, and knows no particular one. The owner can have both folders too."""

import glob
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from krabice import settings
from krabice.common import CONFIG, DATA, HOME, PACKAGE, KrabiceError, short
from krabice.sites import parse_site

PLACES = (CONFIG, Path(__file__).parent)  # the owner's own ones win over the ready-made ones
FILES = {"agents": "agent.toml", "bundles": "bundle.toml"}
SHARED = DATA / "shared"
INSIDE = Path("/opt/krabice")  # where a krabice sees shared software
LOGINS = DATA / "logins"
# What a bundle may loosen in the krabice's container, under [container]. `container_options` says how.
RULES = ("allow_setuid_programs", "allow_chroot_and_sethostname", "unmask_proc_and_sys", "add_tun_device", "add_nvidia_devices",
         "allow_systemd")


@dataclass
class Bundle:
    key: str
    place: Path             # its folder
    name: str
    contents: str = ""      # what is in it, in a few words
    after: str = ""         # the bundle it follows in the lists, instead of its place in the alphabet
    packages: list[str] = field(default_factory=list)  # Debian packages
    source: dict = field(default_factory=dict)         # where packages come from that Debian doesn't have: url, suite and key
    script: str = ""        # fills the shared folder once, or runs in every krabice if there is none
    shared: str = ""        # a folder for all krabice: "read" or "write"
    env: dict = field(default_factory=dict)
    path: list[str] = field(default_factory=list)      # folders with programs
    sites: list[str] = field(default_factory=list)     # what it needs. With the internet off, they open only if the owner allows them
    home: dict = field(default_factory=dict)  # files in the krabice's home: "skills", "about" or a file of the bundle
    about: str = ""         # what agents should know, added to krabice's instructions for them
    agree: str = ""         # what the owner has to accept
    warning: str = ""       # what no longer works without it
    folder: dict = field(default_factory=dict)  # a folder the owner already has: places and help
    container: dict = field(default_factory=dict)  # which of the RULES it needs
    mount_nvidia_driver: bool = False  # the files of this computer's driver appear in its folder, read-only
    login: dict = field(default_factory=dict)   # command, the variable for the token, and its pattern

    @property
    def short_name(self) -> str:
        """Without what is in brackets."""
        return self.name.partition(" (")[0]

    @property
    def shared_folder(self) -> Path:
        return SHARED / self.key

    @property
    def inside(self) -> Path:
        return INSIDE / self.key

    @property
    def agent(self) -> bool:
        """Agents are chosen on their own, because they need a sign-in."""
        return self.place.parent.name == "agents"

    @property
    def rules(self) -> set[str]:
        return {rule for rule, on in self.container.items() if on}

    @property
    def own(self) -> bool:
        """Whether the owner made it, instead of coming with krabice."""
        return self.place.parent.parent == PLACES[0]

    @property
    def apt_source(self) -> str:
        """The source in the format of apt, together with the key that signs it."""
        if not self.source:
            return ""
        key = "\n".join(f" {line or '.'}" for line in (self.place / self.source["key"]).read_text().splitlines())
        return f"Types: deb\nURIs: {self.source['url']}\nSuites: {self.source['suite']}\nComponents: main\nSigned-By:\n{key}\n"

    @property
    def script_text(self) -> str:
        return (self.place / self.script).read_text() if self.script else ""

    @property
    def secret(self) -> Path:
        """The file that exists once the owner has signed in."""
        return LOGINS / self.key / "token"

    def fill(self, text: str, chosen: dict) -> str:
        """Replace {shared} and {folder} by the paths in the krabice."""
        places = {"shared": self.inside, "folder": chosen.get(self.key, "")}
        return re.sub(r"\{(shared|folder)\}", lambda found: str(places[found[1]]), text)


KINDS = {"packages": list, "path": list, "sites": list, "env": dict, "home": dict, "folder": dict,
         "source": dict, "container": dict, "contents": str, "after": str, "login": dict, "name": str, "script": str, "shared": str, "about": str, "agree": str, "warning": str,
         "mount_nvidia_driver": bool}


def load(key: str) -> Bundle:
    """An agent or a bundle. They can't share a name, because each has one folder for all krabice."""
    found = _files().get(key, [])
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", key) or key == "skills" or not found:
        raise KrabiceError(f"There is no agent or bundle called “{key}”. The agents are: {', '.join(keys('agents'))}. "
                           f"The bundles are: {', '.join(keys('bundles'))}")
    if len({file.name for file in found}) > 1:
        raise KrabiceError(f"“{key}” is the name of an agent and of a bundle. Rename one of them: {' or '.join(short(file.parent) for file in found)}")
    source, where = found[0].parent, short(found[0])

    def wrong(option, problem):
        raise KrabiceError(f"{where}, option “{option}”: {problem}")

    try:
        values = tomllib.loads(found[0].read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise KrabiceError(f"{where} isn't valid: {error}") from None
    for option, value in values.items():
        if option not in KINDS:
            wrong(option, "it is unknown.")
        if not isinstance(value, KINDS[option]):
            wrong(option, f"this must be {settings.KINDS[KINDS[option]]}.")
        if KINDS[option] is list and not all(isinstance(item, str) for item in value):
            wrong(option, "this must be a list of texts.")
    if bool(values.get("login")) != (found[0].name == FILES["agents"]):
        wrong("login", "an agent needs a sign-in, and only agents have one. Agents are in the folder “agents”, everything else in “bundles”.")
    if values.get("shared", "") not in ("", "read", "write"):
        wrong("shared", "choose “read” or “write”.")
    if values.get("shared") and values.get("mount_nvidia_driver"):
        wrong("mount_nvidia_driver", "this needs the folder of the bundle for itself, so leave out “shared”.")
    for package in values.get("packages", []):
        if not PACKAGE.fullmatch(package):
            wrong("packages", f"“{package}” isn't a Debian package name.")
    if apt := values.get("source"):
        if set(apt) != {"url", "suite", "key"} or not all(isinstance(value, str) and value.isprintable() for value in apt.values()):
            wrong("source", "it needs “url”, “suite” and “key”, all as texts.")
        if not apt["url"].startswith("https://") or not (source / apt["key"]).is_file():
            wrong("source", "the url must start with https://, and the key must be a file next to this one.")
    for variable, value in values.get("env", {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variable) or not isinstance(value, str):
            wrong("env", f"“{variable}” isn't a variable with a text.")
    for rule, value in values.get("container", {}).items():
        if rule not in RULES:
            wrong("container", f"“{rule}” is unknown. These exist: {', '.join(RULES)}.")
        if not isinstance(value, bool):
            wrong(f"container.{rule}", "this must be true or false.")
    for file in [values.get("script", ""), *(v for v in values.get("home", {}).values() if v not in ("skills", "about"))]:
        if file and not (source / file).is_file():
            wrong("script or home", f"the file “{file}” is missing.")
    for name in values.get("home", {}):
        if name.startswith("/") or ".." in Path(name).parts:
            wrong("home", f"“{name}” must be a path inside the home folder.")
    try:
        values["sites"] = [parse_site(site)[0] for site in values.get("sites", [])]
    except KrabiceError as error:
        wrong("sites", str(error))
    return Bundle(key=key, place=source, **{"name": key, **values})


def _files() -> dict[str, list[Path]]:
    """All descriptions by name, the owner's own ones first."""
    found: dict[str, list[Path]] = {}
    for place in PLACES:
        for folder, name in FILES.items():
            for file in place.glob(f"{folder}/*/{name}"):
                found.setdefault(file.parent.name, []).append(file)
    return found


def keys(kind: str = "") -> list[str]:
    """All names, or those of the “agents” or “bundles” only."""
    return sorted(key for key, files in _files().items() if not kind or files[0].name == FILES[kind])


def agents() -> list[Bundle]:
    return sorted((load(key) for key in keys("agents")), key=lambda agent: agent.own)


def software() -> list[Bundle]:
    """Those that are ticked at first come first, and the owner's own ones last."""
    found = [load(key) for key in keys("bundles")]
    return sorted(found, key=lambda bundle: (bundle.own, bundle.key not in settings.DEFAULTS["software"]["bundles"],
                                              bundle.after or bundle.key, bool(bundle.after)))


def find_folder(bundle: Bundle) -> str:
    """Look for the owner's folder in the usual places. The newest version wins."""
    for place in bundle.folder.get("places", []):
        pattern = str(HOME / place[2:]) if place.startswith("~/") else place
        if found := sorted(path for path in glob.glob(pattern) if Path(path).is_dir()):
            return short(found[-1])
    return ""
