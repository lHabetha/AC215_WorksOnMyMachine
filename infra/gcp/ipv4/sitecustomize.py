"""Make gcloud's Python try IPv4 before IPv6 (loaded through PYTHONPATH by infra/gcp/config.sh).

Some networks (the team's included, 20 Oct 2026) advertise IPv6 but black-hole it towards Google: gcloud REST calls
then stall ~75 s per connection, and the IAP SSH tunnel (tunnel.cloudproxy.app) fails outright with
"Error during local connection to [stdin]". curl is unaffected because it races IPv4 and IPv6 (happy eyeballs).
Only the address order changes; IPv6-only hosts still work.
"""

import socket

_getaddrinfo = socket.getaddrinfo


def _ipv4_first(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
    res = _getaddrinfo(*args, **kwargs)
    return [r for r in res if r[0] == socket.AF_INET] + [r for r in res if r[0] != socket.AF_INET]


socket.getaddrinfo = _ipv4_first
