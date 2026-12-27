"""Entries of the lists of sites that are always allowed or always blocked."""

import ipaddress
import re
from urllib.parse import urlsplit

from krabice.common import KrabiceError

LABEL = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9])?")
# In "co.uk" and the like, the second part belongs to everybody too.
SHARED_SECOND = {"ac", "co", "com", "edu", "gov", "net", "org"}


def parse_site(text: str) -> tuple[str, str]:
    """Return the entry to store, and a note if it differs from what was typed."""
    typed = text.strip()
    entry = typed.lower()
    if not entry:
        raise KrabiceError("The site is empty. For example: github.com")
    if "://" in entry:
        try:
            entry = urlsplit(entry).hostname or ""
        except ValueError:
            entry = ""
    elif address := _address(entry):
        return address, "" if address == entry else f"Saved as {address}."
    else:
        entry = re.sub(r"[/?#].*", "", entry)
        entry = re.sub(r":\d+$", "", entry)
    entry = entry.removeprefix("*.").strip(".")
    if address := _address(entry):
        return address, f"Saved as {address}."

    try:
        entry = entry.encode("idna").decode() if not entry.isascii() else entry
    except UnicodeError:
        entry = ""
    labels = entry.split(".")
    if entry in ("", "*") or (len(labels) == 1 and LABEL.fullmatch(entry)):
        raise KrabiceError(
            f"“{typed}” is far too broad or incomplete. Name one site, for example github.com"
        )
    if len(entry) > 253 or not all(LABEL.fullmatch(part) for part in labels) or labels[-1].isdigit():
        raise KrabiceError(f"“{typed}” isn't a valid site or IPv4 address. For example: github.com or 203.0.113.7")
    if len(labels) == 2 and len(labels[1]) == 2 and labels[0] in SHARED_SECOND:
        raise KrabiceError(f"“{typed}” is far too broad, it covers everything under .{entry}. Name one site.")
    note = "" if entry == typed else f"Saved as {entry}. It covers the site and all its subdomains."
    return entry, note


def _address(entry: str) -> str:
    if re.fullmatch(r"\[?[0-9a-f:.]*:[0-9a-f:.]*:[0-9a-f:.]*\]?(/\d+)?", entry):
        raise KrabiceError("Lists work with IPv4 addresses only. Use the name of the site instead.")
    if not re.fullmatch(r"[\d.]+(/\d+)?", entry):
        return ""
    try:
        network = ipaddress.IPv4Network(entry, strict=False)
    except ValueError:
        raise KrabiceError(f"“{entry}” isn't a valid IPv4 address or range. For example: 203.0.113.0/24") from None
    if network.prefixlen < 8:
        raise KrabiceError(f"“{entry}” is far too broad. A range can't be larger than /8.")
    return str(network.network_address) if network.prefixlen == 32 else str(network)


def is_address(entry: str) -> bool:
    return bool(re.fullmatch(r"[\d.]+(/\d+)?", entry))


def covers(wide: str, narrow: str) -> bool:
    """Does one entry include the other?"""
    if is_address(wide) != is_address(narrow):
        return False
    if is_address(wide):
        return ipaddress.IPv4Network(narrow).subnet_of(ipaddress.IPv4Network(wide))
    return narrow == wide or narrow.endswith("." + wide)
