import ipaddress
import random

from cod_region_filter import cidr
from cod_region_filter.firewall import nets, subtract


def test_parse_matches_the_standard_library_and_rejects_the_rest():
    assert cidr.parse_v4("10.1.2.3/24") == (int(ipaddress.ip_address("10.1.2.0")), 24)
    assert cidr.parse_v4("10.1.2.3") == (int(ipaddress.ip_address("10.1.2.3")), 32)
    assert cidr.parse_v4("0.0.0.0/0") == (0, 0)
    assert cidr.parse_v4("10.1.2.3/255.255.255.0") == cidr.parse_v4("10.1.2.0/24")
    for bad in ("", "10.1", "10.1.2.300", "10.1.2.3/33", "10.1.2.3/x", "2001:db8::/32", "a.b.c.d"):
        assert cidr.parse_v4(bad) is None


def test_merge_and_subtract_match_the_standard_library():
    rng = random.Random(7)

    def some(count):
        return [
            f"10.0.{rng.randrange(8)}.{rng.randrange(256)}/{rng.randrange(20, 33)}"
            for _ in range(count)
        ]

    for _ in range(50):
        ranges, keep = some(12), some(6)
        parsed = [ipaddress.ip_network(c, strict=False) for c in ranges]
        assert nets(ranges) == tuple(
            (int(n.network_address), int(n.netmask))
            for n in ipaddress.collapse_addresses(parsed)
        )
        left = {int(a) for c in subtract(ranges, keep) for a in ipaddress.ip_network(c)}
        want = {int(a) for n in parsed for a in n} - {
            int(a) for c in keep for a in ipaddress.ip_network(c, strict=False)
        }
        assert left == want
