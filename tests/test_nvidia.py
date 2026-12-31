"""The bundle NVIDIA: CUDA in a krabice, and what stays closed. Needs an NVIDIA graphics card with a working driver."""

import re
from pathlib import Path

import pytest
from conftest import run

DRIVER = Path("/sys/module/nvidia/version")
pytestmark = pytest.mark.skipif(not DRIVER.exists(), reason="this computer has no running NVIDIA driver")
PLACE = "/opt/krabice/nvidia"
# Opens the first card, writes something into its memory and reads it back.
CUDA = """python3 - <<'END'
from ctypes import *
cuda = CDLL("libcuda.so.1")
def call(name, *arguments):
    result = getattr(cuda, name)(*arguments)
    assert result == 0, (name, result)
device, context, memory, back = c_int(), c_void_p(), c_uint64(), create_string_buffer(6)
call("cuInit", 0)
call("cuDeviceGet", byref(device), 0)
call("cuCtxCreate_v2", byref(context), 0, device)
call("cuMemAlloc_v2", byref(memory), c_size_t(1 << 20))
call("cuMemcpyHtoD_v2", memory, b"works", c_size_t(6))
call("cuMemcpyDtoH_v2", back, memory, c_size_t(6))
print(back.value.decode())
END
"""


def as_t3(script):
    """With the variables that T3 and its agents have. `podman exec` doesn't know them."""
    return f". /run/krabice/env\n{script}"


def ident(name):
    return run("podman", "container", "inspect", "-f", "{{.Id}}", f"krabice-{name}").stdout


@pytest.fixture(scope="module")
def name(world):
    name = world.new("nvidia", world.folder("alpha", file="alpha"))
    before = ident(name)
    assert world.agent(name, "ls /dev/nvidia*").returncode != 0
    assert "vulnerabilities in NVIDIA's driver" in world.krabice(name, "bundle", "install", "nvidia", ok=False).text
    text = world.krabice(name, "bundle", "install", "nvidia", "--yes").text
    assert "in a new container" in text and "$ ldconfig -p" in text and ident(name) == before
    text = world.krabice(name, "restart", "--yes").text
    assert re.search(r"> mount /\S+/libcuda\.so\.[\d.]+ at \S+/tools/nvidia/libcuda\.so\.1 \(read-only\)", text), text
    assert ident(name) != before
    return name


def test_cuda(world, name):
    result = world.agent(name, as_t3(CUDA))
    assert result.stdout == "works\n", result.stdout + result.stderr


def test_both_names_of_the_library(world, name):
    result = world.agent(name, as_t3(CUDA.replace("libcuda.so.1", "libcuda.so")))
    assert result.stdout == "works\n", result.stdout + result.stderr


def test_nvidia_smi(world, name):
    result = world.agent(name, as_t3("nvidia-smi -L; nvidia-smi --query-gpu=driver_version --format=csv,noheader"))
    assert "GPU 0: " in result.stdout, result.stdout + result.stderr
    assert result.stdout.split()[-1] == DRIVER.read_text().strip()


def test_everything_else_stays_closed(world, name):
    found = world.agent(name, "grep -E '^(Cap|NoNew|Seccomp:)' /proc/self/status").stdout
    assert dict(line.split(":\t") for line in found.splitlines()) == {
        **{f"Cap{kind}": "0" * 16 for kind in ("Inh", "Prm", "Eff", "Bnd", "Amb")}, "NoNewPrivs": "1", "Seccomp": "2"}
    devices = set(world.agent(name, "ls /dev").stdout.split())
    assert {"nvidiactl", "nvidia-uvm"} < devices and not {"nvidia-modeset", "nvidia-uvm-tools", "dri"} & devices


def test_driver_is_read_only(world, name):
    from krabice import nvidia
    library = nvidia.driver_files()["libcuda.so.1"]

    def state():
        status = library.stat()
        return status.st_ino, status.st_mode, status.st_size, status.st_mtime_ns

    before, inside = state(), f"{PLACE}/libcuda.so.1"
    attack = f"(echo x > {inside}; chmod 777 {inside}; rm -f {inside}; mv {PLACE} {PLACE}.moved; umount {inside}; touch {PLACE}/new) 2>/dev/null; echo tried"
    assert world.agent(name, attack).stdout == "tried\n"
    world.admin(name, attack)
    assert state() == before
    assert world.agent(name, f"test -s {inside} -a ! -e {PLACE}/new").returncode == 0
    assert world.agent(name, as_t3(CUDA)).stdout == "works\n"


def test_restart_and_removal(world, name):
    before = ident(name)
    world.krabice(name, "restart", "--yes")
    assert ident(name) == before and world.agent(name, as_t3(CUDA)).stdout == "works\n"
    world.krabice(name, "bundle", "remove", "nvidia")
    text = world.krabice(name, "restart", "--yes").text
    assert re.search(r"> delete \S+/tools/nvidia/libcuda\.so\.1\n", text) and ident(name) != before
    assert not list((world.data(name) / "tools/nvidia").iterdir())
    assert world.agent(name, f"ls /dev/nvidia* {PLACE}/*").stdout == ""
    assert "LD_LIBRARY_PATH" not in world.agent(name, "cat /run/krabice/env").stdout
