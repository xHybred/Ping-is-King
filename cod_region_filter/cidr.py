"""IPv4 range arithmetic on plain integers.

The same few thousand ranges are parsed on every rule change, and the
``ipaddress`` module takes longer for that than everything else in the rebuild.
"""

from __future__ import annotations

from functools import lru_cache
from ipaddress import IPv4Network
from socket import inet_aton, inet_ntoa
from typing import Iterable, Iterator

FULL = 0xFFFFFFFF


@lru_cache(maxsize=32768)
def parse_v4(cidr: str) -> tuple[int, int] | None:
    """Return (network, prefix length), or None when this is not IPv4."""
    address, _, length = cidr.partition("/")
    if address.count(".") != 3:
        return None
    length = length or "32"
    if not length.isdecimal():
        try:
            length = str(IPv4Network(cidr, strict=False).prefixlen)
        except ValueError:
            return None
    if int(length) > 32:
        return None
    try:
        value = int.from_bytes(inet_aton(address), "big")
    except (OSError, UnicodeError):
        return None
    prefix = int(length)
    return value & mask(prefix), prefix


def mask(prefix: int) -> int:
    return FULL ^ (FULL >> prefix)


def spans(cidrs: Iterable[str]) -> list[tuple[int, int]]:
    """Sorted, merged (first, last) address pairs."""
    found = []
    for cidr in cidrs:
        net = parse_v4(cidr)
        if net is not None:
            found.append((net[0], net[0] | (FULL >> net[1])))
    found.sort()
    out: list[tuple[int, int]] = []
    for low, high in found:
        if out and low <= out[-1][1] + 1:
            if high > out[-1][1]:
                out[-1] = (out[-1][0], high)
        else:
            out.append((low, high))
    return out


def blocks(low: int, high: int) -> Iterator[tuple[int, int]]:
    """Fewest (network, prefix length) pairs that cover low to high exactly."""
    while low <= high:
        size = low & -low or FULL + 1
        while low + size - 1 > high:
            size >>= 1
        yield low, 33 - size.bit_length()
        low += size


def text(network: int, prefix: int) -> str:
    return f"{inet_ntoa(network.to_bytes(4, 'big'))}/{prefix}"
