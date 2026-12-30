"""NVIDIA graphics cards: what a krabice needs from this computer to compute on them."""

import re
import shutil
from pathlib import Path

from krabice import podman
from krabice.common import KrabiceError, listed

VERSION = Path("/sys/module/nvidia/version")  # of the running driver
CARDS = Path("/proc/driver/nvidia/gpus")
DEVICES = Path("/dev")
CONTROL = 255  # the number of nvidiactl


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
                   why="Ask NVIDIA's helper to load the driver and to create the devices of the graphics card")
    if not VERSION.exists() or not _cards():
        raise KrabiceError("NVIDIA's own driver doesn't run on this computer, or it finds no graphics card. The driver “nouveau” "
                           "isn't enough. Check it with: nvidia-smi")
    if helper and missing():  # with -u, the number is that of CUDA's device, not of a card
        podman.run("nvidia-modprobe", "-u", "-c", "0", why="Ask NVIDIA's helper to load the part of the driver that CUDA needs, and to create its device")
    if left := missing():
        if not helper:
            raise KrabiceError(f"{listed(left)} {'is' if len(left) == 1 else 'are'} missing, and so is the program that creates "
                               "such devices. Install it with: sudo apt install nvidia-modprobe\n  It is in Debian's section “contrib”.")
        raise KrabiceError(f"NVIDIA's helper couldn't create {listed(left)}. Restart the computer and try again.")
