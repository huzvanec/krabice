"""Which folders of the computer a krabice may see."""

import os
from pathlib import Path

from krabice.common import CONFIG, DATA, HOME, KrabiceError, short, show

# Logins, keys and krabice's own data. Folders inside or around them are refused too.
PRIVATE = [CONFIG, DATA] + [
    HOME / part
    for part in (
        ".ssh", ".gnupg", ".password-store", ".aws", ".kube", ".docker", ".android",
        ".mozilla", ".thunderbird", ".pki", ".config/chromium", ".config/google-chrome",
        ".config/BraveSoftware", ".config/gh", ".config/containers",
        ".local/share/keyrings", ".local/share/containers", ".local/share/kwalletd",
        ".claude", ".codex", ".gemini", ".azure", ".m2", ".config/gcloud", ".config/github-copilot", ".config/rclone",
        ".cargo/credentials.toml", ".cargo/credentials", ".gradle/gradle.properties",  # the rest of these folders may be added
        ".var/app", "snap",  # the data of Flatpak's and Snap's programs, such as browsers
    )
]
# Programs of the computer, or places where a folder would hide the krabice's own system.
SYSTEM = [Path(part) for part in (
    "/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/opt/krabice", "/opt/t3", "/proc", "/root",
    "/run", "/sbin", "/sys", "/tmp", "/usr", "/var",
)]
# Files in here can start programs on the computer.
STARTS_PROGRAMS = [HOME / part for part in (".config", ".local/bin", "bin", ".local/share/applications", ".vscode", ".bashrc.d", ".nvm")]


def overlaps(one: Path, other: Path) -> bool:
    return one.is_relative_to(other) or other.is_relative_to(one)


def check_folder(path: Path, system_too: bool = False) -> Path:
    """Follow links, then refuse anything that would show private files. Returns the real path."""
    try:
        real = path.expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise KrabiceError(f"The folder {short(path)} doesn't exist. Check the spelling or create it first.") from None
    shown = short(real) if real == path else f"{short(path)}, which leads to {short(real)},"
    if not real.is_dir():
        raise KrabiceError(f"{shown} isn't a folder. Add the folder that contains it.")
    if HOME.is_relative_to(real):
        raise KrabiceError(
            f"{'Your home folder' if real == HOME else shown} would show the krabice all your files. "
            "Add only the project folder."
        )
    if ".git" in real.parts:
        raise KrabiceError(f"{shown} can't be added, because Git runs scripts from there on your computer.")
    for private in PRIVATE:
        place = private.resolve()
        if real == place:
            raise KrabiceError(f"{shown} holds private data. Pick a different folder.")
        if place.is_relative_to(real):
            raise KrabiceError(f"{shown} contains private data ({short(private)}). Pick a more specific folder.")
        if real.is_relative_to(place):
            where = f"krabice's own data ({short(private)})." if private in (CONFIG, DATA) else f"{short(private)}, which holds private data."
            raise KrabiceError(f"{shown} is inside {where} Pick a different folder.")
    for system in [] if system_too else SYSTEM:
        if overlaps(real, system):
            raise KrabiceError(f"{shown} can't be added, because {system} belongs to the system.")
    return real


def repositories(folder: Path) -> list[Path]:
    """Git projects in a folder: itself, and up to two levels below."""
    found, level = [], [folder]
    for depth in range(3):
        following = []
        for place in level:
            try:
                inside = [entry for entry in os.scandir(place) if entry.is_dir(follow_symlinks=False)]
            except OSError:
                continue
            if any(entry.name == ".git" for entry in inside):
                found.append(place)
            following += [Path(entry.path) for entry in inside
                          if not entry.name.startswith(".") and entry.name != "node_modules"]
        level = following
    return sorted(found)


def git_folders(folder: Path) -> list[dict]:
    """The mounts for all Git projects in a folder."""
    return [place for project in repositories(folder) for place in protect_hooks(project)]


def protect_hooks(project: Path) -> list[dict]:
    """Mounts that keep an agent from leaving a Git hook, which would run on the computer. The .git
    folder is mounted on itself, because the agent could rename it otherwise."""
    hooks = project / ".git/hooks"
    if hooks.is_symlink():
        return []
    if not hooks.is_dir():
        show("This folder will be read-only for agents, so they can't leave a script that Git runs on your computer", f"> create {short(hooks)}")
        hooks.mkdir()
    return [{"path": str(project / ".git"), "readonly": False}, {"path": str(hooks), "readonly": True}]


def starts_programs(path: Path) -> bool:
    return any(overlaps(path, risky) for risky in STARTS_PROGRAMS)
