"""The network rules of a krabice, written for nftables and dnsmasq."""

import socket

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
    """What is ticked, in words."""
    return ", ".join(label for tick, label in TICKS.items() if network[tick]) or "only allowed sites"


def addresses(tick: str) -> str:
    """The addresses that a tick opens, for the owner. The computer's usual one is also the krabice's own, so it isn't named."""
    return {"internet": "all other IPv4 addresses", "computer": COMPUTER, "local": ", ".join(LOCAL_RANGES)}[tick]


def allowed_sites(network: dict, extra: list[str]) -> list[str]:
    """What is always allowed, without entries that are blocked. Blocking always wins."""
    wanted = dict.fromkeys([*network["allowed"], *extra])
    return [site for site in wanted if not any(covers(bad, site) for bad in network["blocked"])]


def firewall(network: dict, computer: list[str], extra: list[str] = ()) -> str:
    """Rules for nft. Loading them replaces the old ones in one step.

    The order decides: always blocked, always allowed, then the ticks.
    """
    def group(name, addresses):
        elements = f"elements = {{ {', '.join(addresses)} }};" if addresses else ""
        return f"  set {name} {{ type ipv4_addr; flags interval; auto-merge; {elements} }}"

    def decide(tick):
        return "accept" if network[tick] else "reject"

    rules = [
        'oifname "lo" accept',
        "ip daddr @blocked reject",
        "ct state established,related accept",
        f"ip daddr {RESOLVER} meta skuid 0 meta l4proto {{ tcp, udp }} th dport 53 accept",
        "meta nfproto ipv6 reject",  # a server in a blocked range could have an IPv6 address too
        "meta l4proto { tcp, udp } th dport 53 reject",  # another DNS server would answer for blocked sites
        "ip daddr @allowed accept",
        "ip daddr @names accept",
        f"ip daddr @computer {decide('computer')}",  # before the local ranges, because its addresses can be in them
        f"ip daddr @local {decide('local')}",
        "ip daddr @never reject",
        decide("internet"),
    ]
    return "\n".join([
        "table inet krabice {}",
        "delete table inet krabice",
        "table inet krabice {",
        group("blocked", [site for site in network["blocked"] if is_address(site)]),
        group("allowed", [site for site in allowed_sites(network, extra) if is_address(site)]),
        group("names", []),  # dnsmasq adds the addresses of allowed names here
        group("computer", [COMPUTER, *computer]),
        group("local", LOCAL_RANGES),
        group("never", NEVER),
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
    for site in allowed_sites(network, extra):
        if not is_address(site):
            lines += [f"server=/{site}/{RESOLVER}", f"nftset=/{site}/4#inet#krabice#names"]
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
