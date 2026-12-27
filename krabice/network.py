"""The network rules of a krabice, written for nftables and dnsmasq."""

from krabice.sites import covers, is_address

RESOLVER = "169.254.1.1"  # where Podman answers DNS questions
T3_PORT = 3773

# Private, shared, link-local, multicast and reserved ranges.
NOT_PUBLIC = """0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12
192.0.0.0/24 192.0.2.0/24 192.88.99.0/24 192.168.0.0/16 198.18.0.0/15 198.51.100.0/24
203.0.113.0/24 224.0.0.0/4 240.0.0.0/4""".split()


def allowed_sites(network: dict, extra: list[str]) -> list[str]:
    """The whitelist without entries that the blacklist covers. The blacklist always wins."""
    wanted = dict.fromkeys([*network["whitelist"], *extra])
    return [site for site in wanted if not any(covers(bad, site) for bad in network["blacklist"])]


def firewall(network: dict, computer: list[str], extra: list[str] = ()) -> str:
    """Rules for nft. Loading them replaces the old ones in one step."""
    mode = network["mode"]
    allowed = [site for site in allowed_sites(network, extra) if is_address(site)]
    blocked = [site for site in network["blacklist"] if is_address(site)]

    def group(name, addresses):
        elements = f"elements = {{ {', '.join(addresses)} }};" if addresses else ""
        return f"  set {name} {{ type ipv4_addr; flags interval; auto-merge; {elements} }}"

    rules = [
        'oifname "lo" accept',
        "ip daddr @blocked reject",
        "ct state established,related accept",
        f"ip daddr {RESOLVER} meta skuid 0 meta l4proto {{ tcp, udp }} th dport 53 accept",
    ]
    if mode == "everything":
        rules += ["accept"]
    else:
        rules += ["meta nfproto ipv6 reject"]
        if mode == "selected":
            rules += ["ip daddr @chosen accept"]
        rules += ["ip daddr @private reject"]
        if mode == "selected":
            rules += ["ip daddr @names accept", "reject"]
        else:
            rules += ["meta l4proto { tcp, udp } th dport 53 reject", "accept"]
    return "\n".join([
        "table inet krabice {}",
        "delete table inet krabice",
        "table inet krabice {",
        group("blocked", blocked),
        group("chosen", allowed if mode == "selected" else []),
        group("private", [*NOT_PUBLIC, *computer]),
        group("names", []),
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
        "cache-size=1000", "pid-file=/run/krabice/dns.pid",
    ]
    if network["mode"] != "everything":
        lines.append("filter-AAAA")
    if network["mode"] == "selected":
        for site in allowed_sites(network, extra):
            if not is_address(site):
                lines += [f"server=/{site}/{RESOLVER}", f"nftset=/{site}/4#inet#krabice#names"]
    else:
        lines.append(f"server={RESOLVER}")
    lines += [f"address=/{site}/" for site in network["blacklist"] if not is_address(site)]
    return "\n".join(lines) + "\n"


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
