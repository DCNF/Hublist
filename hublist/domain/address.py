"""Hub address parsing, normalization and protocol rules."""

from __future__ import annotations

import ipaddress
import re
import urllib.parse
from dataclasses import dataclass
from typing import Final

DEFAULT_PORT: Final = 411

_HOSTNAME_RE: Final = re.compile(r"[a-z0-9_](?:[a-z0-9_.-]*[a-z0-9_])?")
_IPV6_RE: Final = re.compile(r"[0-9a-f:.]+(?:%[0-9a-z._-]+)?")

AddressKey = tuple[str, str, int]
"""Identity of a hub endpoint: (scheme, lowercase host, port).

The query string (ADC keyprint) is deliberately excluded: the same hub is
regularly published with and without ``?kp=...``. Comparison of raw query
strings stays case-sensitive, so callers must never lowercase a whole URL.
"""


@dataclass(frozen=True, slots=True)
class Protocol:
    name: str
    kind: str  # "dc" or "adc"
    secure: bool


PROTOCOLS: Final[dict[str, Protocol]] = {
    "dchub": Protocol("dchub", "dc", False),
    "dchubs": Protocol("dchubs", "dc", True),
    "nmdc": Protocol("nmdc", "dc", False),
    "nmdcs": Protocol("nmdcs", "dc", True),
    "adc": Protocol("adc", "adc", False),
    "adcs": Protocol("adcs", "adc", True),
}


@dataclass(frozen=True, slots=True)
class _ParsedAddress:
    scheme: str
    host: str
    port: int
    path: str
    query: str


def _parse(raw: str) -> _ParsedAddress | None:
    candidate = raw.strip()
    if not candidate:
        return None
    if "://" not in candidate:
        candidate = "dchub://" + candidate
    try:
        parts = urllib.parse.urlsplit(candidate)
        scheme = parts.scheme.lower()
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if scheme not in PROTOCOLS or not host:
        return None
    host = host.lower().rstrip(".")
    if not _valid_host(host):
        return None
    if port is None:
        port = DEFAULT_PORT
    if not 1 <= port <= 65535:
        return None
    return _ParsedAddress(
        scheme=scheme,
        host=host,
        port=port,
        path=parts.path.rstrip("/"),
        query=parts.query,
    )


def _join_path(path: str, query: str) -> str:
    if query and not path:
        # Published ADC keyprint URLs use the "adcs://host:port/?kp=..." form.
        return "/"
    return path


def _valid_host(host: str) -> bool:
    pattern = _IPV6_RE if ":" in host else _HOSTNAME_RE
    return pattern.fullmatch(host) is not None


def normalize_address(raw: str) -> str | None:
    """Return the canonical form of a hub address, or ``None`` if invalid."""
    parsed = _parse(raw)
    if parsed is None:
        return None
    host = f"[{parsed.host}]" if ":" in parsed.host else parsed.host
    query = f"?{parsed.query}" if parsed.query else ""
    path = _join_path(parsed.path, parsed.query)
    return f"{parsed.scheme}://{host}:{parsed.port}{path}{query}"


def address_key(address: str) -> AddressKey | None:
    """Return the identity key (scheme, host, port) of an address."""
    parsed = _parse(address)
    if parsed is None:
        return None
    return (parsed.scheme, parsed.host, parsed.port)


def scheme_of(address: str) -> str:
    scheme, separator, _ = address.partition("://")
    return scheme.lower() if separator else ""


def is_ip_address(address: str) -> bool:
    """True when the host part is an IP literal rather than a hostname."""
    parsed = _parse(address)
    if parsed is None:
        return False
    try:
        ipaddress.ip_address(parsed.host.split("%", 1)[0])
    except ValueError:
        return False
    return True


def protocol(scheme: str) -> Protocol | None:
    return PROTOCOLS.get(scheme.lower())


def is_dc_scheme(scheme: str) -> bool:
    info = PROTOCOLS.get(scheme.lower())
    return info is not None and info.kind == "dc"


def is_adc_scheme(scheme: str) -> bool:
    info = PROTOCOLS.get(scheme.lower())
    return info is not None and info.kind == "adc"


def is_secure_scheme(scheme: str) -> bool:
    info = PROTOCOLS.get(scheme.lower())
    return info is not None and info.secure


def protocol_priority(address: str) -> int:
    """Sort priority used to pick the preferred address of a hub (lower is better)."""
    parsed = _parse(address)
    if parsed is None:
        return 6
    scheme = parsed.scheme
    if is_adc_scheme(scheme):
        if is_secure_scheme(scheme):
            return 1 if parsed.query.startswith("kp=") else 2
        return 3
    if is_dc_scheme(scheme):
        return 4 if is_secure_scheme(scheme) else 5
    return 6
