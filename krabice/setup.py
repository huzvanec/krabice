"""Checks whether this computer can run krabice, and says what to do if not."""

import getpass
import os
import shutil
from pathlib import Path

from krabice import podman
from krabice.common import DATA


def problems() -> list[str]:
    found, path = [], podman.PATH
    if os.getuid() == 0:
        return ["Run krabice as your ordinary user, without sudo."]
    needed = {
        "podman": "podman", "catatonit": "catatonit", "newuidmap": "uidmap", "nft": "nftables", "pasta": "passt",
        "nsenter": "util-linux", "unshare": "util-linux", "git": "git", "systemd-run": "systemd",
    }
    missing = sorted({package for program, package in needed.items() if not shutil.which(program, path=path)})
    if missing:
        found.append(f"Missing programs. Install with: sudo apt install {' '.join(missing)}")
    user = getpass.getuser()
    for file in ("/etc/subuid", "/etc/subgid"):
        try:
            lines = [line.split(":") for line in Path(file).read_text().splitlines()]
        except OSError:
            lines = []
        if not any(line[0] in (user, str(os.getuid())) for line in lines):
            found.append(
                f"Missing ID range in {file} for rootless Podman. Add with: "
                f"sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 {user}"
            )
            break
    session = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    if not session.is_dir():
        found.append("No login session. Log in normally, not with su or sudo.")
    elif not Path("/usr/lib/systemd/user/dbus.socket").exists():
        found.append("Missing D-Bus session services. Install with: sudo apt install dbus-user-session")
    elif not (session / "bus").exists():  # it starts with the session, so not right after the installation
        found.append("No D-Bus connection for Podman yet. Start with: systemctl --user start dbus.socket")
    if not missing:
        version = podman.run("podman", "version", "--format", "{{.Client.Version}}", why="Check the version of Podman")
        if version.returncode:
            found.append(f"Podman failed:\n  {version.stderr.strip()}")
        elif int(version.stdout.split(".")[0]) < 5:
            found.append(f"Podman {version.stdout.strip()} too old. Version 5 or newer needed.")
    free = shutil.disk_usage(DATA if DATA.exists() else Path.home()).free
    if free < 4 * 10**9:
        found.append(f"Only {free / 1e9:.1f} GB of free disk space. About 4 GB needed.")
    return found
