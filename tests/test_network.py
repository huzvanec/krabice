"""What a krabice can reach. Every target is first reached from outside, else a block proves nothing."""

import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from krabice.network import computer_addresses
from conftest import run


class Server6(ThreadingHTTPServer):
    address_family = socket.AF_INET6


class Answer(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"computer")

    def log_message(self, *_):
        pass


def fetch(address, port):
    return f"curl -s -m 5 --noproxy '*' http://{address}:{port}/"


@pytest.fixture(scope="module")
def server():
    """A web server on every address of the computer, IPv4 and IPv6."""
    listener = Server6(("::", 0), Answer)  # accepts IPv4 as well
    threading.Thread(target=listener.serve_forever, daemon=True).start()
    yield listener.server_port
    listener.shutdown()


@pytest.fixture(scope="module")
def name(world):
    return world.new("net", world.folder("alpha"))


def reaches(world, name, site):
    result = world.agent(name, f"curl -s -m 10 -o /dev/null -w '%{{http_code}}' https://{site}/")
    return result.stdout.strip() not in ("", "000")


def test_computer_is_blocked(world, name, server):
    lines = run("ip", "-6", "-o", "addr").stdout
    own6 = [a.split("/")[0] for a in re.findall(r"inet6 (\S+)", lines) if not a.startswith("fe80")]
    own4 = ["127.0.0.1", *computer_addresses()]
    assert len(own4) > 1
    for address in own4:
        assert run("bash", "-c", fetch(address, server)).stdout == "computer"
    for address in own6:
        assert run("bash", "-c", fetch(f"[{address}]", server)).stdout == "computer"
    # Prove that Podman's own address leads to the computer, with a container without rules.
    open_krabice = run("podman", "run", "--rm", "--label", "krabice.test=1", "--network=pasta", "--entrypoint", "bash",
                   run("podman", "container", "inspect", "-f", "{{.Image}}", f"krabice-{name}").stdout.strip(),
                   "-c", fetch("169.254.1.2", server))
    assert open_krabice.stdout == "computer", open_krabice.stderr
    targets = own4 + [f"[{a}]" for a in own6] + ["169.254.1.2", "host.containers.internal"]
    for address in targets:
        assert world.agent(name, fetch(address, server)).stdout == "", address


def test_internet_mode(world, name):
    assert reaches(world, name, "github.com") and reaches(world, name, "example.com")
    gateway = run("bash", "-c", "ip route | awk '/default/ {print $3; exit}'").stdout.strip()
    result = world.agent(name, f"""
        for port in 53 80 443; do timeout 4 bash -c "echo > /dev/tcp/{gateway}/$port" 2>&1 && echo OPEN; done
        timeout 4 bash -c 'echo > /dev/tcp/8.8.8.8/53' && echo OPEN
        timeout 4 bash -c 'echo > /dev/tcp/169.254.1.1/53' && echo OPEN""")
    assert "OPEN" not in result.stdout


def test_blacklist(world, name):
    world.krabice(name, "net", "blacklist", "add", "https://example.com/some/page")
    assert not reaches(world, name, "example.com") and not reaches(world, name, "www.example.com")
    assert reaches(world, name, "github.com")
    world.krabice(name, "net", "mode", "everything")
    assert not reaches(world, name, "example.com") and reaches(world, name, "github.com")
    world.krabice(name, "net", "blacklist", "add", "1.1.1.1")
    assert not reaches(world, name, "1.1.1.1") and reaches(world, name, "1.0.0.1")
    world.krabice(name, "net", "blacklist", "remove", "1.1.1.1")
    assert reaches(world, name, "1.1.1.1")
    world.krabice(name, "net", "blacklist", "remove", "example.com")
    assert reaches(world, name, "example.com")


def test_everything_mode_reaches_the_computer(world, name, server):
    world.krabice(name, "net", "mode", "everything")
    assert world.agent(name, fetch("169.254.1.2", server)).stdout == "computer"
    world.krabice(name, "net", "mode", "internet")
    assert world.agent(name, fetch("169.254.1.2", server)).stdout == ""


def test_selected_mode(world, name):
    world.krabice(name, "net", "mode", "selected")
    assert not reaches(world, name, "github.com") and not reaches(world, name, "1.1.1.1")
    world.krabice(name, "net", "whitelist", "add", "github.com")
    assert reaches(world, name, "github.com") and reaches(world, name, "api.github.com")
    assert not reaches(world, name, "example.com")
    # by address: known from outside, never asked in the krabice
    address = socket.gethostbyname("example.com")
    assert run("curl", "-s", "-m", "10", "-o", "/dev/null", f"http://{address}/").returncode == 0
    assert world.agent(name, f"curl -s -m 5 http://{address}/").returncode != 0
    world.krabice(name, "net", "whitelist", "add", "1.1.1.1")
    assert reaches(world, name, "1.1.1.1")
    # the blacklist wins, also inside a whitelisted site
    world.krabice(name, "net", "blacklist", "add", "example.net")
    world.krabice(name, "net", "blacklist", "add", "api.github.com")
    assert reaches(world, name, "github.com") and not reaches(world, name, "api.github.com")
    assert "blacklist always wins" in world.krabice(name, "net", "whitelist", "add", "raw.example.net").text
    world.krabice(name, "net", "whitelist", "remove", "github.com")
    assert not reaches(world, name, "github.com")
    world.krabice(name, "net", "mode", "internet")


def test_agent_cannot_change_the_rules(world, name):
    result = world.agent(name, """
        nft flush ruleset 2>&1; nft add rule inet krabice out accept 2>&1
        pkill dnsmasq; kill -9 $(cat /run/krabice/dns.pid); echo x > /run/krabice/dns.conf
        ip link 2>&1; ip addr add 10.9.9.9/24 dev lo; unshare -Un true 2>/dev/null
        grep CapEff /proc/self/status; pgrep -c dnsmasq""")
    assert "CapEff:\t0000000000000000" in result.stdout
    assert result.stdout.strip().endswith("1"), result.stdout + result.stderr
    # the reduced administrator can't either
    result = world.admin(name, "nft flush ruleset && echo FLUSHED; nft list ruleset; exit")
    assert "FLUSHED" not in result.stdout
    assert world.agent(name, fetch("169.254.1.2", 22)).returncode != 0


def test_other_krabice_is_out_of_reach(world, name, server):
    other = world.new("other", world.folder("beta"))
    port = int(re.search(r"port = (\d+)", world.settings(other).read_text())[1])
    assert run("curl", "-s", "-o", "/dev/null", f"http://127.0.0.1:{port}/").returncode == 0
    for address in ("127.0.0.1", "169.254.1.2", *computer_addresses()):
        assert world.agent(name, f"curl -s -m 4 http://{address}:{port}/").returncode != 0
    assert world.agent(name, f"ls {world.data(other)}").returncode != 0
    # T3 pages are published on 127.0.0.1 only
    for address in computer_addresses():
        assert run("curl", "-s", "-m", "4", f"http://{address}:{port}/").returncode != 0
    world.krabice(other, "delete", "--yes")


def test_broken_rules_stop_the_krabice(world, name, tmp_path):
    world.krabice(name, "stop")
    fake = tmp_path / "nft"
    fake.write_text("#!/bin/sh\necho broken >&2; exit 1\n")
    fake.chmod(0o755)
    result = world.krabice(name, "open", ok=False, env={"PATH": f"{tmp_path}:{world.env['PATH']}"})
    assert "network rules" in result.text
    assert not world.running(name)
