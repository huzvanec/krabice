"""Web servers of a krabice, opened on the computer."""

import re
import socket

import pytest
from krabice.network import computer_addresses
from conftest import run, wait_until

SERVER = """
nohup python3 -c "
import http.server, socket, sys
class S(http.server.ThreadingHTTPServer): address_family = socket.AF_INET6 if ':' in sys.argv[1] else socket.AF_INET
S((sys.argv[1], int(sys.argv[2])), http.server.SimpleHTTPRequestHandler).serve_forever()" {} {} >/dev/null 2>&1 &
"""


def get(port, address="localhost"):
    return run("curl", "-s", "-m", "4", f"http://{address}:{port}/file").stdout


def base(world):
    """Ports that no other test uses at the same time."""
    return 20000 + int(world.id, 16) % 20000


@pytest.fixture(scope="module")
def name(world):
    name = world.new("ports", world.folder("alpha", file="from the krabice"))
    world.agent(name, f"cd {world.work}/alpha" + SERVER.format("127.0.0.1", base(world)) + SERVER.format("::1", base(world) + 1))
    return name


def test_open_and_close(world, name):
    port = base(world)
    assert get(port) == ""
    for number in (port, port + 1):  # IPv4 and IPv6 in the krabice
        assert f"http://localhost:{number}" in world.krabice(name, "port", "add", str(number)).text
        assert wait_until(lambda: get(number) == "from the krabice")
    for address in computer_addresses():
        assert get(port, address) == ""  # not for other devices
    world.krabice(name, "port", "remove", str(port + 1))
    assert get(port + 1) == "" and get(port) == "from the krabice"


def test_taken_port_moves_on(world, name):
    port = base(world) + 10
    world.agent(name, f"cd {world.work}/alpha" + SERVER.format("127.0.0.1", port))
    with socket.create_server(("127.0.0.1", port)):
        assert f"http://localhost:{port + 1}" in world.krabice(name, "port", "add", str(port)).text
        assert get(port + 1) == "from the krabice"
    assert "already open" in world.krabice(name, "port", "add", str(port), ok=False).text
    world.krabice(name, "port", "remove", str(port))


def test_many_large_answers(world, name):
    world.agent(name, f"head -c 30000000 /dev/zero > {world.work}/alpha/large")
    url = f"http://localhost:{base(world)}/large"
    result = run("bash", "-c", f"for i in $(seq 12); do curl -s -m 30 {url} | wc -c & done; wait")
    assert result.stdout.split() == ["30000000"] * 12


def test_reopened_after_a_restart_and_gone_after_a_stop(world, name):
    port = base(world)
    world.krabice(name, "stop")
    assert wait_until(lambda: run("pgrep", "-fc", f"forward.py .* {port}$").stdout.strip() == "0")
    world.krabice(name, "open")
    world.agent(name, f"cd {world.work}/alpha" + SERVER.format("127.0.0.1", port))
    assert wait_until(lambda: get(port) == "from the krabice")
    world.agent(name, "kill 1")  # the Stop button in T3
    assert wait_until(lambda: not world.running(name), 15)
    assert wait_until(lambda: run("pgrep", "-fc", f"forward.py .* {port}$").stdout.strip() == "0")


def test_two_krabice_get_different_ports(world, name):
    others = [world.new(n, world.folder(n), opened=False, own_port=False) for n in ("second", "third")]
    ports = [re.search(r"port = (\d+)", world.settings(n).read_text())[1] for n in others]
    assert ports[0] != ports[1]
    world.krabice(name, "port", "add", ports[1])
    assert re.search(r"localhost:(\d+)", world.krabice(name).stdout.split("Port ")[1])
    assert f"computer = {ports[1]}" not in world.settings(name).read_text()
