"""What a krabice can reach. Every target is first reached from outside, else a block proves nothing."""

import itertools
import json
import os
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from krabice.network import computer_addresses
from conftest import run, wait_until


class Server6(ThreadingHTTPServer):
    address_family = socket.AF_INET6


class Answer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # connections stay open

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "8")
        self.end_headers()
        self.wfile.write(b"computer")

    def log_message(self, *_):
        pass


# A program that keeps one connection open and uses it twice a second. It writes down how often that worked, or the error.
KEEP_OPEN = """
import http.client, os, sys, time
address, port, place = sys.argv[1], int(sys.argv[2]), sys.argv[3]
connection = (http.client.HTTPSConnection if port == 443 else http.client.HTTPConnection)(address, port, timeout=8)
connection.connect()
connection.auto_open = 0  # never connect again
used = 0
while str(used).isdecimal():
    try:
        connection.request("GET", "/robots.txt", headers={"User-Agent": "test"})
        connection.getresponse().read()
        used += 1
    except Exception as error:
        used = type(error).__name__
    with open(place + ".new", "w") as file:
        file.write(str(used))
    os.replace(place + ".new", place)
    time.sleep(0.5)
"""


class Open:
    """An open connection of a program in the krabice."""
    numbers = itertools.count()

    def __init__(self, world, name, address, port=443):
        self.world, self.name, self.place = world, name, f"/tmp/open-{next(self.numbers)}"
        world.agent(name, f"cat > {self.place}.py <<'END'\n{KEEP_OPEN}\nEND\n"
                          f"nohup python3 {self.place}.py {address} {port} {self.place} >/dev/null 2>&1 &")
        assert wait_until(lambda: self.state().isdecimal()), self.state()

    def state(self):
        return self.world.agent(self.name, f"cat {self.place} 2>/dev/null").stdout

    def works(self):
        before = int(self.state())
        return wait_until(lambda: int(self.state()) > before + 1)  # one answer could have been on its way already

    def ended(self):
        """At once, so sooner than the program's own limit of 8 seconds."""
        return wait_until(lambda: not self.state().isdecimal(), 4)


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


def test_ticks_as_commands(world, name, server):
    """Internet is on at first, the other two are off."""
    assert reaches(world, name, "github.com") and world.agent(name, fetch("169.254.1.2", server)).stdout == ""
    text = world.krabice(name, "net", "computer", "on").text
    assert "Internet, This computer\n" in text and f"Address of this computer in “{name}”: 169.254.1.2\n" in text and "\nFor services that listen" in text
    shown = world.krabice(name, "net").stdout
    assert "169.254.1.2" in shown and not any(address in shown for address in computer_addresses())
    assert world.agent(name, fetch("169.254.1.2", server)).stdout == "computer"
    world.krabice(name, "net", "internet", "off")
    assert not reaches(world, name, "github.com") and world.agent(name, fetch("169.254.1.2", server)).stdout == "computer"
    world.krabice(name, "net", "blocked", "add", "169.254.1.2")  # blocking wins over a tick
    assert world.agent(name, fetch("169.254.1.2", server)).stdout == ""
    world.krabice(name, "net", "blocked", "remove", "169.254.1.2")
    world.krabice(name, "net", "computer", "off")
    assert f"Reachable from “{name}”: nothing" in world.krabice(name, "net", "internet", "off").text
    world.krabice(name, "net", "internet", "on")
    assert reaches(world, name, "github.com")


def test_open_connections_end(world, name, server):
    """What gets closed also ends for programs that are already connected."""
    world.krabice(name, "net", "computer", "on")
    computer, internet = Open(world, name, "169.254.1.2", server), Open(world, name, "github.com")
    world.krabice(name, "net", "local", "on")
    assert computer.works() and internet.works()
    world.krabice(name, "net", "local", "off")
    world.krabice(name, "net", "computer", "off")
    assert computer.ended() and internet.works()
    world.krabice(name, "net", "internet", "off")
    assert internet.ended()
    world.krabice(name, "net", "internet", "on")


def test_open_connections_to_allowed_sites_stay(world, name):
    world.krabice(name, "net", "allowed", "add", "github.com")
    world.krabice(name, "net", "internet", "off")
    site = Open(world, name, "github.com")
    world.krabice(name, "net", "allowed", "add", "example.com")
    world.krabice(name, "net", "allowed", "remove", "example.com")
    assert site.works()
    world.krabice(name, "net", "allowed", "remove", "github.com")
    assert site.ended()
    world.krabice(name, "net", "internet", "on")


def test_open_page_of_t3_stays(world, name):
    """It comes from outside, so what the krabice can reach doesn't matter."""
    port = int(re.search(r"port = (\d+)", world.settings(name).read_text())[1])
    with socket.create_connection(("127.0.0.1", port), 5) as page:
        page.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n")
        world.krabice(name, "net", "internet", "off")
        page.sendall(b"Connection: close\r\n\r\n")
        assert page.recv(12) == b"HTTP/1.1 200"
    world.krabice(name, "net", "internet", "on")


def test_lists_as_commands(world, name):
    world.krabice(name, "net", "blocked", "add", "https://example.com/some/page")
    assert not reaches(world, name, "example.com") and not reaches(world, name, "www.example.com")
    assert "Also in the blocked list, which wins" in world.krabice(name, "net", "allowed", "add", "www.example.com").text
    assert not reaches(world, name, "www.example.com")
    world.krabice(name, "net", "blocked", "add", "1.1.1.0/24")
    assert not reaches(world, name, "1.1.1.1") and reaches(world, name, "1.0.0.1")
    assert "covered by 1.1.1.0/24" in world.krabice(name, "net", "blocked", "add", "1.1.1.1", ok=False).text
    for site in ("example.com", "1.1.1.0/24"):
        world.krabice(name, "net", "blocked", "remove", site)
    assert reaches(world, name, "1.1.1.1") and reaches(world, name, "example.com")
    world.krabice(name, "net", "allowed", "remove", "www.example.com")


def test_only_allowed_sites(world, name):
    world.krabice(name, "net", "internet", "off")
    world.krabice(name, "net", "allowed", "add", "github.com")
    assert reaches(world, name, "github.com") and reaches(world, name, "api.github.com") and not reaches(world, name, "example.com")
    # by address: known from outside, never asked in the krabice
    address = socket.gethostbyname("example.com")
    assert run("curl", "-s", "-m", "10", "-o", "/dev/null", f"http://{address}/").returncode == 0
    assert world.agent(name, f"curl -s -m 5 http://{address}/").returncode != 0
    world.krabice(name, "net", "blocked", "add", "api.github.com")  # inside an allowed site
    assert reaches(world, name, "github.com") and not reaches(world, name, "api.github.com")
    # what the chosen tools need is closed too, until the owner allows it
    assert not reaches(world, name, "registry.npmjs.org")
    path = world.settings(name)
    path.write_text(path.read_text().replace("bundles = []", 'bundles = ["latex", "agent"]'))
    folder = world.root / "config/krabice/bundles/agent"
    folder.mkdir(parents=True)
    (folder / "bundle.toml").write_text('sites = ["registry.npmjs.org"]\n')
    assert "blocked sites of agent: registry.npmjs.org" in world.krabice("list").text and "blocked sites" not in world.krabice("list").text
    assert not reaches(world, name, "registry.npmjs.org") and "registry.npmjs.org" in world.krabice(name, "net").stdout
    world.krabice(name, "net", "allowed", "add", "agent")
    assert reaches(world, name, "registry.npmjs.org")
    world.krabice(name, "net", "allowed", "remove", "agent")
    assert not reaches(world, name, "registry.npmjs.org")
    path.write_text(path.read_text().replace('bundles = ["latex", "agent"]', "bundles = []"))
    for what, site in (("allowed", "github.com"), ("blocked", "api.github.com")):
        world.krabice(name, "net", what, "remove", site)
    assert not reaches(world, name, "github.com")
    world.krabice(name, "net", "internet", "on")


# Stand-ins for devices at home: 10.77.0.2 to .4, each with a web server that answers "device". The first one is
# also a DNS server that knows every name, and answers at an IPv6 address that looks public.
DEVICE6 = "[2001:db8:77::2]"
ASK_DEVICE = "dig +short +time=2 +tries=1 @10.77.0.2 example.com"
LISTS = {"allowed": ["10.77.0.2", "github.com"], "blocked": ["10.77.0.3", "example.org"]}


def answers(command):
    return run("bash", "-c", command).stdout.strip()


@pytest.mark.skipif("KRABICE_TEST_HOME" not in os.environ, reason="needs the devices described above, and KRABICE_TEST_HOME=1")
def test_all_combinations(world, name, server):
    """Three ticks make eight combinations, each with something allowed and something blocked."""
    own = computer_addresses()
    assert "10.77.0.1" in own
    # First: everything can be reached from outside, and without rules also from inside a container.
    for target in ("10.77.0.2", "10.77.0.3", "10.77.0.4", DEVICE6):
        assert answers(fetch(target, 80)) == "device", target
    for site in ("github.com", "example.org", "example.com", "1.1.1.1"):
        assert answers(f"curl -s -m 10 -o /dev/null -w '%{{http_code}}' https://{site}/") not in ("", "000"), site
    assert answers(ASK_DEVICE) == "10.77.0.4"
    image = run("podman", "container", "inspect", "-f", "{{.Image}}", f"krabice-{name}").stdout.strip()
    free = run("podman", "run", "--rm", "--label", "krabice.test=1", "--network=pasta", "--entrypoint", "bash", image, "-c",
               f"{fetch(DEVICE6, 80)}; {fetch('10.77.0.4', 80)}; {fetch('169.254.1.2', server)}")
    assert free.stdout == "devicedevicecomputer", free.stderr

    path = world.settings(name)
    good = path.read_text()
    probes = {
        "allowed device": fetch("10.77.0.2", 80), "blocked device": fetch("10.77.0.3", 80), "local": fetch("10.77.0.4", 80),
        "computer": fetch("169.254.1.2", server), "ipv6": fetch(DEVICE6, 80),
        **{label: f"curl -s -m 6 -o /dev/null -w '%{{http_code}}' https://{site}/ | grep -v 000" for label, site in (
            ("allowed site", "github.com"), ("blocked site", "example.org"), ("internet", "example.com"), ("address", "1.1.1.1"))},
        "other dns": "python3 -c \"import socket; s = socket.create_connection(('10.77.0.2', 53), 2)\" 2>&1 | grep -o refused | head -1 | sed 's/refused//'",
        "other dns, udp": "python3 - <<'E'\nimport socket\ns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(2)\n"
                          "s.sendto(bytes.fromhex('123401000001000000000000076578616d706c6503636f6d0000010001'), ('10.77.0.2', 53))\n"
                          "print(s.recv(99) and 'answered')\nE",
    }
    wrong = []
    for internet, computer, local in itertools.product((False, True), repeat=3):
        ticks = {"internet": internet, "computer": computer, "local": local}
        values = "\n".join(f"{key} = {json.dumps(value)}" for key, value in {**ticks, **LISTS}.items())
        path.write_text(re.sub(r"\[network\]\n.*?\n\n", f"[network]\n{values}\n\n", good, flags=re.S))
        assert "unknown" not in world.krabice("list").text
        script = "\n".join(f"( r=$({command}\n); [ -n \"$r\" ] && echo '{label}' ) 2>/dev/null &" for label, command in probes.items())
        reached = set(world.agent(name, f"{script}\nwait").stdout.splitlines())
        expected = {"allowed device", "allowed site"} | {tick for tick, on in ticks.items() if on} | ({"address"} if internet else set())
        if reached != expected:
            wrong.append((ticks, "too much:", reached - expected, "missing:", expected - reached))
    path.write_text(good)
    world.krabice("list")
    assert not wrong, wrong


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


def ticks(world, name, **values):
    """Set ticks in the settings file, and let krabice notice it."""
    path = world.settings(name)
    text = path.read_text()
    for tick, on in values.items():
        text = re.sub(rf"^{tick} = \w+", f"{tick} = {json.dumps(on)}", text, flags=re.M)
    path.write_text(text)
    assert "problem" not in world.krabice("list").text


def test_t3_of_another_krabice_stays_closed_with_all_ticks(world, name, server):
    other = world.new("ticked", world.folder("ticked"))
    port = int(re.search(r"port = (\d+)", world.settings(other).read_text())[1])
    page = "curl -s -m 4 -o /dev/null -w '%{{http_code}}' --noproxy '*' http://{}:{}/"
    assert run("bash", "-c", page.format("127.0.0.1", port)).stdout == "200"
    ticks(world, name, internet=True, computer=True, local=True)
    # Another server of the computer answers, so the ticks are really on
    assert world.agent(name, fetch("169.254.1.2", server)).stdout == "computer"
    places = ["localhost", "127.0.0.1", "[::1]", "169.254.1.2", "169.254.1.1", "host.containers.internal", f"{other}.localhost", *computer_addresses()]
    reached = [place for place in places if world.agent(name, page.format(place, port)).stdout not in ("", "000")]
    ticks(world, name, computer=False, local=False)
    world.krabice(other, "delete", "--yes")
    assert not reached


def test_blocked_site_by_its_address(world, name):
    """Known and accepted: blocking a name doesn't block its address. Blocking the address does, and so does no internet."""
    world.krabice(name, "net", "blocked", "add", "example.com")
    address = socket.gethostbyname("example.com")
    known = f"curl -s -m 8 -o /dev/null -w '%{{http_code}}' --resolve example.com:443:{address} https://example.com/"
    assert run("bash", "-c", known).stdout == "200" and not reaches(world, name, "example.com")
    assert world.agent(name, known).stdout == "200"
    world.krabice(name, "net", "internet", "off")
    assert world.agent(name, known).stdout == "000"
    world.krabice(name, "net", "internet", "on")
    world.krabice(name, "net", "blocked", "add", address)
    assert world.agent(name, known).stdout == "000"
    for site in ("example.com", address):
        world.krabice(name, "net", "blocked", "remove", site)


@pytest.mark.skipif("KRABICE_TEST_HOME" not in os.environ, reason="needs the devices described above, and KRABICE_TEST_HOME=1")
def test_computer_gets_another_address(world, name, server):
    """Known and accepted: until a restart, a new address, such as in another Wi-Fi, counts as local network. The krabice starts while 10.77.0.1 doesn't exist yet: only krabice's own
    list of addresses is changed for that, because the test can't change the computer's."""
    before = (f"import sys; sys.path.insert(0, {str(world.source)!r}); from krabice import cli, network; real = network.computer_addresses\n"
              "network.computer_addresses = lambda: [a for a in real() if a != '10.77.0.1']\nsys.exit(cli.main())")
    assert run("bash", "-c", fetch("10.77.0.1", server)).stdout == "computer"
    ticks(world, name, local=True)
    assert world.agent(name, fetch("10.77.0.1", server)).stdout == ""  # with the address known, "computer" decides
    world.krabice(name, "stop")
    started = run("python3", "-B", "-c", before, name, "start", env=world.env)
    assert started.returncode == 0, started.stderr[-500:]
    world.krabice("list")  # by now the computer has its new address, and krabice looked at everything again
    answer = world.agent(name, fetch("10.77.0.1", server)).stdout
    world.krabice(name, "restart", "--yes")
    assert answer == "computer" and world.agent(name, fetch("10.77.0.1", server)).stdout == ""
    ticks(world, name, local=False)


def test_broken_rules_stop_the_krabice(world, name, tmp_path):
    world.krabice(name, "stop")
    fake = tmp_path / "nft"
    fake.write_text("#!/bin/sh\necho broken >&2; exit 1\n")
    fake.chmod(0o755)
    result = world.krabice(name, "open", ok=False, env={"PATH": f"{tmp_path}:{world.env['PATH']}"})
    assert "network rules" in result.text
    assert not world.running(name)
