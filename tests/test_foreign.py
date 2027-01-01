"""krabice must never touch containers, volumes, networks and images that it didn't make."""

import re
from contextlib import contextmanager

import pytest
from conftest import run, wait_until

from krabice import containers


def get(port, host="127.0.0.1"):
    return run("curl", "-g", "-s", "-m", "4", f"http://{host}:{port}/hostname").stdout


def answers(other, port, host="127.0.0.1"):
    """Whether the other container's web server can be reached. Rarely it can't, so the failed test shows more then."""
    if wait_until(lambda: get(port, host) == "theirs\n"):
        return True
    for command in (f"curl -g -v -m 4 http://{host}:{port}/hostname", f"podman ps -a --filter name={other}", f"podman logs {other}",
                    f"podman exec {other} curl -s -m 4 http://127.0.0.1/hostname", f"ss -ltnp 'sport = :{port}'", "ip -brief address"):
        shown = run("sh", "-c", command)
        print(f"$ {command}\n{shown.stdout}{shown.stderr}")
    return False


@contextmanager
def server(foreign, address, port):
    """Somebody else's container with a web server, published on the computer."""
    name = f"{foreign.containers[-1]}-web{port}"
    if ":" in address and not run("ip", "-6", "addr", "show", "scope", "global").stdout:
        pytest.skip("Podman publishes nothing at ::1 on a computer without an IPv6 address")
    # Podman's network helper, pasta, may hold the port of the last container for a moment. Podman doesn't notice that
    # for 0.0.0.0: pasta gets the port only for IPv6 then, and 127.0.0.1 never answers.
    assert containers.port_becomes_free(port, 10), f"Port {port} is still used"
    made = run("podman", "run", "-d", "--name", name, "--hostname", "theirs", "--label", "krabice.test=1", "--stop-timeout", "0", "-w", "/etc",
               "-p", f"{address}:{port}:80", foreign.image, "python3", "-m", "http.server", "80", "--bind", "::")
    try:
        assert made.returncode == 0, made.stderr
        yield name
    finally:
        run("podman", "rm", "-f", "-t", "0", name)


@pytest.fixture(scope="module")
def ports(world, foreign):
    """A krabice, and numbers that no other test uses."""
    return world.new("ports", world.folder("ports")), 41000 + int(world.id, 16) % 9000


def test_a_foreign_container_took_the_port_of_t3(world, foreign, ports):
    name, _ = ports
    world.krabice(name, "stop")
    port = int(re.search(r"port = (\d+)", world.settings(name).read_text())[1])
    with server(foreign, "127.0.0.1", port) as other:
        assert answers(other, port)
        text = world.krabice(name, "open", ok=False).text
        assert f"Port {port} already used by the container “{other}”" in text and not world.running(name)
        assert get(port) == "theirs\n"
    world.krabice(name, "open")


@pytest.mark.parametrize("address", ["127.0.0.1", "0.0.0.0", "[::1]"])
def test_a_foreign_container_uses_the_number(world, foreign, ports, address):
    name, port = ports
    with server(foreign, address, port) as other:
        host = address.replace("0.0.0.0", "127.0.0.1")
        assert answers(other, port, host)
        assert f"http://localhost:{port + 1}\n" in world.krabice(name, "port", "add", str(port)).stdout  # the next free one
        world.krabice(name, "port", "remove", str(port))
        assert "already used" in world.krabice(name, "port", "add", str(port), "--as", str(port), ok=False).text
        path = world.settings(name)
        good = path.read_text()
        path.write_text(good + f"\n[[ports]]\nkrabice = {port}\ncomputer = {port}\n")  # it took the port later
        if address != "[::1]":
            assert f"{port} is used by the container “{other}” on your computer" in world.krabice("list").text
        path.write_text(good)
        world.krabice("list")
        run("podman", "stop", other)
        assert f"http://localhost:{port + 1}\n" in world.krabice(name, "port", "add", str(port)).stdout  # it needs it again later
        world.krabice(name, "port", "remove", str(port))
        assert run("podman", "start", other).returncode == 0 and answers(other, port, host)


def test_a_foreign_container_as_host_port(world, foreign, ports):
    """Such as a database in a container that listens only on 127.0.0.1."""
    name, port = ports
    with server(foreign, "127.0.0.1", port):
        assert world.agent(name, f"curl -s -m 4 localhost:{port}/hostname").stdout == ""
        world.krabice(name, "host-port", "add", str(port), "--yes")
        assert world.agent(name, f"curl -s -m 4 localhost:{port}/hostname").stdout == "theirs\n"
        world.krabice(name, "host-port", "remove", str(port))
        assert get(port) == "theirs\n"


def test_a_new_krabice_avoids_ports_of_stopped_containers(world, foreign):
    first = "import sys; sys.path.insert(0, {!r}); from krabice import containers as c, podman; print(c.free_port(c.FIRST_PORT, c.ports_in_use() | set(podman.published_ports())))"
    code = first.format(str(world.source))
    port = int(run("python3", "-B", "-c", code, env=world.env).stdout.split()[-1])
    with server(foreign, "127.0.0.1", port) as other:
        run("podman", "stop", other)
        name = world.new("avoid", "none", opened=False, own_port=False)
        assert f"port = {port}\n" not in world.settings(name).read_text()


def test_nothing_foreign_is_touched(world, foreign):
    before = foreign.state()
    name = world.new("own", world.folder("alpha", file="alpha"))
    for words in (["list"], [name, "apt", "install", "hello", "--yes"], [name, "net", "internet", "off"], [name, "port", "add", "5173"],
                  [name, "clean"], [name, "apt", "remove", "hello"], [name, "restart", "--yes"], [name, "stop"], [name, "start"]):
        world.krabice(*words)
        assert foreign.state() == before, words
    # Leftovers of krabice are removed, those of others aren't.
    image = run("podman", "container", "inspect", "-f", "{{.Image}}", f"krabice-{name}").stdout.strip()
    run("podman", "run", "-d", "--name", f"krabice-{name}.new", "--label", f"krabice.name={name}", image, "sleep", "60")
    world.krabice("list")
    assert run("podman", "container", "exists", f"krabice-{name}.new").returncode == 1
    world.krabice(name, "delete", "--yes")
    assert run("podman", "container", "exists", f"krabice-{name}").returncode == 1
    assert foreign.state() == before
