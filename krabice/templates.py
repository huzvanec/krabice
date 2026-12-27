"""Templates add tools to a krabice. This file reads them, and knows no particular tool."""

import glob
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from krabice import settings
from krabice.common import CONFIG, DATA, HOME, KrabiceError, short
from krabice.sites import parse_site

BUILT_IN = Path(__file__).parent / "templates"
OWN = CONFIG / "templates"
SHARED = DATA / "shared"
INSIDE = Path("/opt/krabice")  # where a krabice sees shared tools
LOGINS = DATA / "logins"
PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]+")


@dataclass
class Template:
    key: str
    source: Path
    name: str
    packages: list[str] = field(default_factory=list)  # Debian packages
    script: str = ""        # fills the shared folder once, or runs in every krabice if there is none
    shared: str = ""        # a folder for all krabice: "read" or "write"
    env: dict = field(default_factory=dict)
    path: list[str] = field(default_factory=list)      # folders with programs
    sites: list[str] = field(default_factory=list)     # open even without the tick for the internet
    home: dict = field(default_factory=dict)  # files in the krabice's home: "skills", "about" or a file of the template
    agree: str = ""         # what the owner has to accept
    warning: str = ""       # what no longer works without it
    folder: dict = field(default_factory=dict)  # a folder the owner already has: places and help
    login: dict = field(default_factory=dict)   # command, the variable for the token, and its pattern

    @property
    def shared_folder(self) -> Path:
        return SHARED / self.key

    @property
    def inside(self) -> Path:
        return INSIDE / self.key

    @property
    def agent(self) -> bool:
        """Agents are chosen on their own, because they need a sign-in."""
        return bool(self.login)

    @property
    def script_text(self) -> str:
        return (self.source / self.script).read_text() if self.script else ""

    @property
    def secret(self) -> Path:
        """The file that exists once the owner has signed in."""
        return LOGINS / self.key / "token"

    def fill(self, text: str, chosen: dict) -> str:
        """Replace {shared} and {folder} by the paths in the krabice."""
        places = {"shared": self.inside, "folder": chosen.get(self.key, "")}
        return re.sub(r"\{(shared|folder)\}", lambda found: str(places[found[1]]), text)


KINDS = {"packages": list, "path": list, "sites": list, "env": dict, "home": dict, "folder": dict,
         "login": dict, "name": str, "script": str, "shared": str, "agree": str, "warning": str}


def load(key: str) -> Template:
    """A template of the owner wins over a ready-made one with the same name."""
    source = next((base / key for base in (OWN, BUILT_IN) if (base / key / "template.toml").is_file()), None)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", key) or key == "skills" or not source:
        raise KrabiceError(f"There is no template called “{key}”. The templates are: {', '.join(keys())}")
    where = short(source / "template.toml")

    def wrong(option, problem):
        raise KrabiceError(f"{where}, option “{option}”: {problem}")

    try:
        values = tomllib.loads((source / "template.toml").read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise KrabiceError(f"{where} isn't valid: {error}") from None
    for option, value in values.items():
        if option not in KINDS:
            wrong(option, "it is unknown.")
        if not isinstance(value, KINDS[option]):
            wrong(option, f"this must be {settings.KINDS[KINDS[option]]}.")
        if KINDS[option] is list and not all(isinstance(item, str) for item in value):
            wrong(option, "this must be a list of texts.")
    if values.get("shared", "") not in ("", "read", "write"):
        wrong("shared", "choose “read” or “write”.")
    for package in values.get("packages", []):
        if not PACKAGE.fullmatch(package):
            wrong("packages", f"“{package}” isn't a Debian package name.")
    for variable, value in values.get("env", {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variable) or not isinstance(value, str):
            wrong("env", f"“{variable}” isn't a variable with a text.")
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
    return Template(key=key, source=source, **{"name": key, **values})


def keys() -> list[str]:
    return sorted({path.parent.name for base in (BUILT_IN, OWN) for path in base.glob("*/template.toml")})


def agents() -> list[Template]:
    return [template for key in keys() if (template := load(key)).agent]


def tools() -> list[Template]:
    """Those that are ticked at first come first."""
    found = [template for key in keys() if not (template := load(key)).agent]
    return sorted(found, key=lambda template: template.key not in settings.DEFAULTS["tools"]["templates"])


def find_folder(template: Template) -> str:
    """Look for the owner's folder in the usual places. The newest version wins."""
    for place in template.folder.get("places", []):
        pattern = str(HOME / place[2:]) if place.startswith("~/") else place
        if found := sorted(path for path in glob.glob(pattern) if Path(path).is_dir()):
            return short(found[-1])
    return ""
