"""NVIDIA graphics cards: what a krabice needs from this computer to compute on them."""

import re
import shutil
from functools import lru_cache
from pathlib import Path

from krabice import podman
from krabice.common import KrabiceError, listed

VERSION = Path("/sys/module/nvidia/version")  # of the running driver
CARDS = Path("/proc/driver/nvidia/gpus")
DEVICES = Path("/dev")
LIBRARIES = Path("/etc/ld.so.cache")  # the system's list of libraries
CONTROL = 255  # the number of nvidiactl
# Libraries for pictures on a screen. A krabice has no screen.
GRAPHICS = re.compile(r"GL|-(egl|gl|tls|rtcore|ngx|wayland|vulkan|present|gtk|fbc|vksc|xcfg)|vdpau|optix")
NOT_RUNNING = ("NVIDIA's own driver doesn't run on this computer, or it finds no graphics card. The driver “nouveau” "
               "isn't enough. Check it with: nvidia-smi")


def _cards() -> list[int]:
    """The numbers of the cards, as in /dev/nvidia0."""
    found = (re.search(r"^Device Minor:\s*(\d+)", file.read_text(), re.M) for file in CARDS.glob("*/information"))
    return sorted(int(number[1]) for number in found if number)


def devices() -> list[Path]:
    """What programs open to compute on the cards. Leaves out what is for displays (nvidia-modeset and /dev/dri)
    and for watching other programs (nvidia-uvm-tools)."""
    return [DEVICES / name for name in ("nvidiactl", "nvidia-uvm", *(f"nvidia{number}" for number in _cards()))]


def prepare_devices() -> None:
    """After the computer has started, some of the devices are missing until a program needs them, usually CUDA's."""
    def missing(*names: str) -> list[str]:
        return [str(device) for device in devices() if not device.exists() and device.name not in names]

    helper = shutil.which("nvidia-modprobe", path=podman.PATH)
    if helper and (not VERSION.exists() or missing("nvidia-uvm")):
        podman.run("nvidia-modprobe", "-c", CONTROL, *(part for number in _cards() or [0] for part in ("-c", number)),
                   why="Load the NVIDIA driver and create the devices of the graphics card")
    if not VERSION.exists() or not _cards():
        raise KrabiceError(NOT_RUNNING)
    if helper and missing():  # with -u, the number is that of CUDA's device, not of a card
        podman.run("nvidia-modprobe", "-u", "-c", "0", why="Load the CUDA part of the NVIDIA driver and create its device")
    if left := missing():
        if not helper:
            raise KrabiceError(f"{listed(left)} {'is' if len(left) == 1 else 'are'} missing, and so is the program that creates "
                               "such devices. Install it with: sudo apt install nvidia-modprobe\n  It is in Debian's section “contrib”.")
        raise KrabiceError(f"NVIDIA's helper couldn't create {listed(left)}. Restart the computer and try again.")


def driver_files() -> dict[str, Path]:
    """The driver's libraries for computing, and nvidia-smi, by the names under which programs look for them. They have
    to be those of the running driver, and each way to install it puts them somewhere else, so the system is asked."""
    if not VERSION.exists():
        raise KrabiceError(NOT_RUNNING)
    version, found, other = VERSION.read_text().strip(), {}, False
    known = podman.run("ldconfig", "-p", why=f"Find the libraries of the NVIDIA driver {version}",
                       check="The system's list of libraries couldn't be read.").stdout
    for name, kind, path in re.findall(r"^\s*(\S+) \(([^)]*)\) => (.+)$", known, re.M):
        if "x86-64" not in kind or name.endswith(".so") or GRAPHICS.search(name):
            continue
        file = Path(path).resolve()
        if file.is_file() and file.name.endswith(f".so.{version}"):
            found.setdefault(name, file)
        elif name == "libcuda.so.1":
            other = True
    if "libcuda.so.1" not in found:
        if other:
            raise KrabiceError(f"NVIDIA's driver {version} runs, but its library for CUDA has another version. Usually the driver "
                               "was updated, and works again after a restart of the computer.")
        raise KrabiceError("NVIDIA's driver runs, but its library for CUDA isn't installed. In Debian it is the package libcuda1.")
    found["libcuda.so"] = found["libcuda.so.1"]  # meant for compilers, but many programs ask for this name
    if program := shutil.which("nvidia-smi", path=podman.PATH):
        found["nvidia-smi"] = Path(program).resolve()
    return found


def shown_files() -> dict[str, Path]:
    """The driver's files for the owner to see. Empty if something is wrong with them, which the start tells. The screen asks every few seconds, so the system is only asked again after a change."""
    return _shown_files(*(file.stat().st_mtime_ns if file.exists() else 0 for file in (VERSION, LIBRARIES)))


@lru_cache(maxsize=1)
def _shown_files(*_changed: int) -> dict[str, Path]:
    try:
        return driver_files()
    except KrabiceError:
        return {}
