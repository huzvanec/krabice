"""The network rules of a krabice, written for nftables and dnsmasq."""

import hashlib
import json
import socket

from krabice.common import listed
from krabice.sites import covers, is_address

RESOLVER = "169.254.1.1"  # where Podman answers DNS questions
COMPUTER = "169.254.1.2"  # where Podman makes the computer reachable
T3_PORT = 3773

# The three ticks. What none of them opens stays closed.
TICKS = {"internet": "Internet", "computer": "This computer", "local": "Local network"}
LOCAL_RANGES = "10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10".split()  # the last one is also used by VPNs
# Special, link-local, multicast and reserved ranges.
NEVER = """0.0.0.0/8 127.0.0.0/8 169.254.0.0/16 192.0.0.0/24 192.0.2.0/24 192.88.99.0/24 198.18.0.0/15
198.51.100.0/24 203.0.113.0/24 224.0.0.0/4 240.0.0.0/4""".split()
PUBLIC_ONLY = {"internet": True, "computer": False, "local": False, "allowed": [], "blocked": [], "host_ports": []}


def summary(network: dict) -> str:
    """What it can reach, in a few words."""
    ticked, more = [label for tick, label in TICKS.items() if network[tick]], []
    if (allowed := len(allowed_sites(network))) and not network["internet"]:
        more.append(f"{allowed} allowed site{'s' * (allowed > 1)}")
    if ports := network["host_ports"]:
        more.append(f"port{'s' * (len(ports) > 1)} {listed([str(port) for port in ports])} of this computer")
    return ", ".join([*ticked, *more]) if ticked else f"only {listed(more)}" if more else "nothing"


def addresses(tick: str) -> str:
    """The addresses that a tick opens, for the owner. The computer's usual one is also the krabice's own, so it isn't named."""
    return {"internet": "all other IPv4 addresses", "computer": COMPUTER, "local": ", ".join(LOCAL_RANGES)}[tick]


def allowed_sites(network: dict, extra: list[str] = ()) -> list[str]:
    """What is always allowed, without entries that are blocked. Blocking always wins. `extra` is only for the time of an installation."""
    wanted = dict.fromkeys([*network["allowed"], *extra])
    return [site for site in wanted if not entry_for(network, "blocked", site)]


def entry_for(network: dict, kind: str, site: str) -> str:
    """The entry of the “allowed” or “blocked” list that covers a site: itself or a wider one. Empty if there is none."""
    entries = network[kind]
    return site if site in entries else next((entry for entry in entries if covers(entry, site)), "")


def is_allowed(network: dict, site: str) -> bool:
    """Whether a site stays open with the internet off."""
    return bool(entry_for(network, "allowed", site)) and not entry_for(network, "blocked", site)


def site_set(network: dict, site: str) -> str:
    """The set for the addresses of one allowed name. If a part of the site gets blocked, its set has another name and
    so starts empty, because the blocked part's addresses may be in it."""
    parts = sorted(bad for bad in network["blocked"] if covers(site, bad))
    return "site_" + hashlib.sha256(" ".join([site, *parts]).encode()).hexdigest()[:16]


def known_addresses(listing: str) -> dict[str, list[str]]:
    """The addresses that dnsmasq found so far, by set, from what `nft -j list sets` prints."""
    sets = [entry["set"] for entry in json.loads(listing or "{}").get("nftables", []) if "set" in entry]
    return {found["name"]: found.get("elem", []) for found in sets
            if found["table"] == "krabice" and found["name"].startswith("site_")}


def firewall(network: dict, computer: list[str], extra: list[str] = (), known: dict[str, list[str]] | None = None) -> str:
    """Rules for nft. Loading them replaces the old ones in one step.

    The order decides: always blocked, always allowed, then the ticks. That is also true for open connections, so
    sites that are still allowed need their `known` addresses again: programs don't ask for the name of an open one.
    """
    def group(name, addresses, options="flags interval; auto-merge; "):
        elements = f"elements = {{ {', '.join(addresses)} }};" if addresses else ""
        return f"  set {name} {{ type ipv4_addr; {options}{elements} }}"

    def decide(tick):
        return "accept" if network[tick] else "goto refuse"

    names = [site_set(network, site) for site in allowed_sites(network, extra) if not is_address(site)]
    rules = [
        'oifname "lo" accept',
        "ip daddr @blocked goto refuse",
        "ct direction reply ct state established,related accept",  # answers to who may come in. All else is checked again
        f"ip daddr {RESOLVER} meta skuid 0 meta l4proto {{ tcp, udp }} th dport 53 accept",
        "meta nfproto ipv6 goto refuse",  # a server in a blocked range could have an IPv6 address too
        "meta l4proto { tcp, udp } th dport 53 goto refuse",  # another DNS server would answer for blocked sites
        "ip daddr @allowed accept",
        *(f"ip daddr @{name} accept" for name in names),
        f"ip daddr @computer {decide('computer')}",  # before the local ranges, because its addresses can be in them
        f"ip daddr @local {decide('local')}",
        "ip daddr @never goto refuse",
        decide("internet"),
    ]
    return "\n".join([
        "table inet krabice {}",
        "delete table inet krabice",
        "table inet krabice {",
        group("blocked", [site for site in network["blocked"] if is_address(site)]),
        group("allowed", [site for site in allowed_sites(network, extra) if is_address(site)]),
        *(group(name, (known or {}).get(name, []), "") for name in names),  # dnsmasq adds the addresses here
        group("computer", [COMPUTER, *computer]),
        group("local", LOCAL_RANGES),
        group("never", NEVER),
        "  chain refuse {",
        "    meta l4proto tcp reject with tcp reset",  # ends an open connection at once, instead of letting it hang
        "    reject",
        "  }",
        "  chain out { type filter hook output priority 0; policy drop;",
        *(f"    {rule}" for rule in rules),
        "  }",
        "  chain in { type filter hook input priority 0; policy drop;",
        '    iifname "lo" accept',
        "    ct state established,related accept",
        f"    tcp dport {T3_PORT} accept",
        "  }",
        "}",
        "",
    ])


def resolver(network: dict, extra: list[str] = ()) -> str:
    """Settings for dnsmasq, the only DNS server the agent can reach."""
    lines = [
        "no-resolv", "no-hosts", "listen-address=127.0.0.1", "bind-interfaces", "user=root",
        "cache-size=1000", "pid-file=/run/krabice/dns.pid", "filter-AAAA",
    ]
    if network["internet"] or network["local"]:  # devices there can have names too
        lines.append(f"server={RESOLVER}")
    names = [site for site in allowed_sites(network, extra) if not is_address(site)]
    for site in names:
        # dnsmasq uses only the line of the narrowest site. The wider ones need the address too, in case only they stay.
        sets = ",".join(f"4#inet#krabice#{site_set(network, wide)}" for wide in names if covers(wide, site))
        lines += [f"server=/{site}/{RESOLVER}", f"nftset=/{site}/{sets}"]
    lines += [f"address=/{site}/" for site in network["blocked"] if not is_address(site)]
    return "\n".join(lines) + "\n"


def address_in_network() -> str:
    """How other devices in the local network reach this computer. Nothing is sent for this."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return next(iter(computer_addresses()), "")


def computer_addresses() -> list[str]:
    """This computer's own IPv4 addresses. Some may be public, so the ranges don't cover them."""
    found, previous = set(), ""
    with open("/proc/net/fib_trie") as file:
        for line in file:
            line = line.strip()
            if line == "/32 host LOCAL":
                found.add(previous.removeprefix("|-- "))
            previous = line
    return sorted(address for address in found if not address.startswith("127."))
