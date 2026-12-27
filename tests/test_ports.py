"""Web servers of a krabice, opened on the computer."""

import os
import re
import socket
import threading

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
        said = world.krabice(name, "port", "add", str(number)).text
        assert f"http://localhost:{number}" in said and "\n  systemctl --user list-units 'krabice-*'" in said
        assert wait_until(lambda: get(number) == "from the krabice")
    for address in computer_addresses():
        assert get(port, address) == ""  # not for other devices
    world.krabice(name, "port", "remove", str(port + 1))
    assert get(port + 1) == "" and get(port) == "from the krabice"


def services(name):
    result = run("systemctl", "--user", "list-units", f"krabice-{name}-*", "--plain", "--no-legend")
    return {line.split()[0]: line.split(None, 4)[4] for line in result.stdout.splitlines()}


def test_the_forwarder_is_a_named_service(world, name):
    port = base(world)
    unit = f"krabice-{name}-port-{port}.service"
    assert services(name) == {unit: f"krabice: opens port {port} of “{name}” at localhost"}
    before = run("systemctl", "--user", "show", "--property=MainPID", unit).stdout
    text = world.krabice(name, "port", "add", str(port)).text  # the same again changes nothing
    assert f"http://localhost:{port}" in text
    world.krabice(name, "idle", "2h")
    assert run("systemctl", "--user", "show", "--property=MainPID", unit).stdout == before
    run("systemctl", "--user", "stop", unit)
    assert get(port) == "" and not services(name)
    assert get(port) == "" and "port forwarder" in world.krabice(name, "port", "add", str(port)).stderr  # opens it again
    assert get(port) == "from the krabice" and list(services(name)) == [unit]


def test_choosing_the_number(world, name):
    port = base(world) + 10
    world.agent(name, f"cd {world.work}/alpha" + SERVER.format("127.0.0.1", port))
    with socket.create_server(("127.0.0.1", port)):
        assert f"http://localhost:{port + 1}" in world.krabice(name, "port", "add", str(port)).text  # nobody there to ask
        assert get(port + 1) == "from the krabice"
        assert "already used" in world.krabice(name, "port", "add", str(port), "--as", str(port), ok=False).text
    world.krabice(name, "port", "add", str(port), "--as", str(port + 2))
    assert get(port + 2) == "from the krabice" and get(port + 1) == ""
    assert world.settings(name).read_text().count(f"krabice = {port}") == 1
    assert services(name)[f"krabice-{name}-port-{port}.service"].endswith(f"as port {port + 2}")
    for wrong in (["--as"], ["--as", "x"], ["--as", "80"], ["--as", "4", "5"]):
        world.krabice(name, "port", "add", str(port), *wrong, ok=False)
    world.krabice(name, "port", "remove", str(port))
    assert get(port + 2) == ""


def test_a_port_that_gets_taken(world, name):
    """The settings have a number that another program took while the krabice was stopped."""
    port = base(world) + 20
    path = world.settings(name)
    good = path.read_text()
    with socket.create_server(("127.0.0.1", port)):
        path.write_text(good + f"\n[[ports]]\nkrabice = {port}\ncomputer = {port}\n")
        text = world.krabice("list").text
        assert "another program on your computer uses" in text and f"port add {port} --as" in text
    path.write_text(good)
    world.krabice("list")


def test_t3_has_no_port_of_its_own_here(world, name):
    own = re.search(r"port = (\d+)", world.settings(name).read_text())[1]
    for words in (["port", "add", "3773"], ["port", "add", "3773", "--network"], ["host-port", "add", own, "--yes"]):
        assert "T3" in world.krabice(name, *words, ok=False).text
    assert "3773" not in world.settings(name).read_text()


def test_a_server_that_listens_only_on_the_computer(world, name):
    with socket.create_server(("127.0.0.1", 0)) as server:
        def answer():
            while True:
                try:
                    connection = server.accept()[0]
                except OSError:
                    return
                connection.sendall(b"HTTP/1.0 200 OK\r\n\r\nonly on the computer")
                connection.recv(1000)
                connection.close()

        threading.Thread(target=answer, daemon=True).start()
        port = server.getsockname()[1]
        assert run("curl", "-s", "-m", "3", f"http://127.0.0.1:{port}/").stdout == "only on the computer"

        def inside(address="localhost"):
            return world.agent(name, f"curl -s -m 3 http://{address}:{port}/").stdout

        world.krabice(name, "net", "computer", "on")
        assert inside() == inside("169.254.1.2") == ""  # the tick isn't enough for 127.0.0.1
        world.krabice(name, "net", "computer", "off")
        world.krabice(name, "host-port", "add", str(port), "--yes")
        assert inside() == "only on the computer" and inside("169.254.1.2") == ""
        assert services(name)[f"krabice-{name}-host-{port}.service"] == f"krabice: lets “{name}” use port {port} of this computer"
        world.krabice(name, "host-port", "remove", str(port))
        assert inside() == ""
        # a number that a program inside uses already
        assert "uses the same number already" in world.krabice(name, "host-port", "add", str(base(world)), "--yes").text
        world.krabice(name, "host-port", "remove", str(base(world)))
        server.shutdown(socket.SHUT_RDWR)


@pytest.mark.skipif("KRABICE_TEST_HOME" not in os.environ, reason="needs the devices described in test_network.py")
def test_for_the_phone(world, name):
    """Another device, in a network of its own, opens a port. T3's page never answers there."""
    port, own = base(world), re.search(r"port = (\d+)", world.settings(name).read_text())[1]

    def phone(number, path="file"):
        return run("curl", "-s", "-m", "5", f"http://10.77.0.2/ask?http://10.77.0.1:{number}/{path}").stdout

    assert get(port) == "from the krabice" and phone(port) == "nothing"
    text = world.krabice(name, "port", "add", str(port), "--network").text
    assert re.search(rf"http://[\d.]+:{port}", text) and "Everyone in that network" in text and "https" in text
    assert phone(port) == "got: from the krabice" and get(port) == "from the krabice"
    assert services(name)[f"krabice-{name}-port-{port}.service"].endswith("for your whole network")
    world.krabice(name, "idle", "3h")
    assert phone(port) == "got: from the krabice"  # other changes don't end it
    assert run("curl", "-s", "-o", "/dev/null", f"http://127.0.0.1:{own}/").returncode == 0 and phone(own, "") == "nothing"
    world.krabice(name, "port", "add", str(port))
    assert phone(port) == "nothing" and get(port) == "from the krabice"
    world.krabice(name, "port", "add", str(port), "--network")
    world.krabice(name, "stop")
    assert "while" in world.krabice(name, "port", "add", str(port), "--network", ok=False).text
    world.krabice(name, "open")
    world.agent(name, f"cd {world.work}/alpha" + SERVER.format("127.0.0.1", port))
    assert wait_until(lambda: get(port) == "from the krabice") and phone(port) == "nothing"


def test_many_large_answers(world, name):
    world.agent(name, f"head -c 30000000 /dev/zero > {world.work}/alpha/large")
    url = f"http://localhost:{base(world)}/large"
    result = run("bash", "-c", f"for i in $(seq 12); do curl -s -m 30 {url} | wc -c & done; wait")
    assert result.stdout.split() == ["30000000"] * 12


def test_reopened_after_a_restart_and_gone_after_a_stop(world, name):
    port = base(world)
    world.krabice(name, "stop")
    assert wait_until(lambda: not services(name))
    world.krabice(name, "open")
    world.agent(name, f"cd {world.work}/alpha" + SERVER.format("127.0.0.1", port))
    assert wait_until(lambda: get(port) == "from the krabice")
    world.agent(name, "kill 1")  # the Stop button in T3
    assert wait_until(lambda: not world.running(name), 15)
    assert wait_until(lambda: not services(name))
    world.krabice(name, "open")
    assert services(name)
    run("podman", "kill", "--signal", "KILL", f"krabice-{name}")
    assert wait_until(lambda: not services(name), 3)


def test_two_krabice_get_different_ports(world, name):
    others = [world.new(n, world.folder(n), opened=False, own_port=False) for n in ("second", "third")]
    ports = [re.search(r"port = (\d+)", world.settings(n).read_text())[1] for n in others]
    assert ports[0] != ports[1]
    world.krabice(name, "port", "add", ports[1])
    assert re.search(r"localhost:(\d+)", world.krabice(name).stdout.split("Port ")[1])
    assert f"computer = {ports[1]}" not in world.settings(name).read_text()
