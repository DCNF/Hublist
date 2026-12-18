"""Hub entity, XML column contract and attribute normalization."""

from __future__ import annotations

import enum
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Final

from . import address as addr

STATUS_ONLINE: Final = "Online"
STATUS_OFFLINE: Final = "Offline"
STATUS_ERROR: Final = "Error"
ENCODING_UTF8: Final = "UTF-8"

SUPPORTED_ENCODINGS: Final[frozenset[str]] = frozenset(
    {
        "utf-8",
        "cp1250",
        "cp1251",
        "cp1252",
        "cp1253",
        "cp1254",
        "cp1256",
        "cp1257",
        "gb18030",
    }
)

_ENCODING_SEPARATORS: Final = re.compile(r"[\s_-]+")
_ENCODING_ALIASES: Final[dict[str, str]] = {
    "utf8": "UTF-8",
    "cp1250": "CP1250",
    "cp1251": "CP1251",
    "cp1252": "CP1252",
    "cp1253": "CP1253",
    "cp1254": "CP1254",
    "cp1256": "CP1256",
    "cp1257": "CP1257",
    "gb18030": "GB18030",
    "windows1250": "CP1250",
    "windows1251": "CP1251",
    "windows1252": "CP1252",
    "windows1253": "CP1253",
    "windows1254": "CP1254",
    "windows1256": "CP1256",
    "windows1257": "CP1257",
}


class Source(enum.Enum):
    OWN = "own"
    EXTERNAL = "external"
    INTERNAL = "internal"


# Best source tag wins when merging: own > external > internal.
SOURCE_RANK: Final[dict[Source, int]] = {Source.OWN: 0, Source.EXTERNAL: 1, Source.INTERNAL: 2}
# Data of the internal (previously published) list is the most trusted.
DATA_RANK: Final[dict[Source, int]] = {Source.INTERNAL: 0, Source.EXTERNAL: 1, Source.OWN: 1}


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    type: str


COLUMNS: Final[tuple[Column, ...]] = (
    Column("Address", "string"),
    Column("Name", "string"),
    Column("Description", "string"),
    Column("Users", "int"),
    Column("Country", "string"),
    Column("Shared", "bytes"),
    Column("Minshare", "bytes"),
    Column("Minslots", "int"),
    Column("Maxhubs", "int"),
    Column("Maxusers", "int"),
    Column("Reliability", "string"),
    Column("Rating", "string"),
    Column("Encoding", "string"),
    Column("Software", "string"),
    Column("Website", "string"),
    Column("Email", "string"),
    Column("ASN", "string"),
    Column("Operators", "int"),
    Column("Bots", "int"),
    Column("Infected", "int"),
    Column("Status", "string"),
    Column("Failover", "string"),
)

INT_FIELDS: Final[tuple[str, ...]] = (
    "users",
    "shared",
    "minshare",
    "minslots",
    "maxhubs",
    "maxusers",
    "operators",
    "bots",
    "infected",
)

FIELD_BY_ATTRIBUTE: Final[dict[str, str]] = {
    "Address": "address",
    "Name": "name",
    "Description": "description",
    "Users": "users",
    "Country": "country",
    "Shared": "shared",
    "Minshare": "minshare",
    "Minslots": "minslots",
    "Maxhubs": "maxhubs",
    "Maxusers": "maxusers",
    "Reliability": "reliability",
    "Rating": "rating",
    "Encoding": "encoding",
    "Software": "software",
    "Website": "website",
    "Email": "email",
    "ASN": "asn",
    "Operators": "operators",
    "Bots": "bots",
    "Infected": "infected",
    "Status": "status",
    "Failover": "failover",
}


@dataclass(frozen=True, slots=True)
class Hub:
    address: str
    name: str = ""
    description: str = ""
    users: str = ""
    country: str = ""
    shared: str = ""
    minshare: str = ""
    minslots: str = ""
    maxhubs: str = ""
    maxusers: str = ""
    reliability: str = ""
    rating: str = ""
    encoding: str = ""
    software: str = ""
    website: str = ""
    email: str = ""
    asn: str = ""
    operators: str = ""
    bots: str = ""
    infected: str = ""
    status: str = ""
    failover: tuple[str, ...] = ()
    source: Source = Source.EXTERNAL


def hub_from_attributes(attrs: Mapping[str, str], *, source: Source) -> Hub:
    """Build a hub from raw XML attributes (unknown attributes are ignored)."""
    values: dict[str, str] = {}
    for attribute, field in FIELD_BY_ATTRIBUTE.items():
        if attribute == "Failover":
            continue
        values[field] = attrs.get(attribute, "").strip()
    failover_raw = attrs.get("Failover", "").strip()
    failover = (failover_raw,) if failover_raw else ()
    return Hub(failover=failover, source=source, **values)


def normalize_numeric(value: str) -> str:
    """Normalize a numeric attribute without losing precision (``0.000000`` -> ``0``)."""
    text = value.strip()
    if not text:
        return ""
    try:
        number = Decimal(text)
    except InvalidOperation:
        return text
    if not number.is_finite():
        return text
    if number == number.to_integral_value():
        return format(int(number), "d")
    return text


_STATUS_CANONICAL: Final[dict[str, str]] = {
    "online": STATUS_ONLINE,
    "offline": STATUS_OFFLINE,
    "error": STATUS_ERROR,
}


def normalize_status(value: str) -> str:
    text = value.strip()
    return _STATUS_CANONICAL.get(text.lower(), text)


def normalize_encoding(value: str) -> str:
    """Canonicalize encoding labels (``CP 1250``/``windows-1250`` -> ``CP1250``).

    Unknown labels are returned stripped and unchanged so callers can still
    validate them against ``SUPPORTED_ENCODINGS``.
    """
    text = value.strip()
    if not text:
        return ""
    key = _ENCODING_SEPARATORS.sub("", text).lower()
    return _ENCODING_ALIASES.get(key, text)


def normalize_hub(hub: Hub) -> Hub | None:
    """Normalize an aggregated hub; ``None`` if its address is unusable."""
    normalized_address = addr.normalize_address(hub.address)
    if normalized_address is None:
        return None
    own_key = addr.address_key(normalized_address)
    failovers: dict[addr.AddressKey, str] = {}
    for raw_failover in hub.failover:
        candidate = addr.normalize_address(raw_failover)
        if candidate is None:
            continue
        key = addr.address_key(candidate)
        if key is None or key == own_key:
            continue
        current = failovers.get(key)
        if current is None or _address_order(candidate) < _address_order(current):
            failovers[key] = candidate
    return replace(
        normalize_fields(hub),
        address=normalized_address,
        failover=tuple(sorted(failovers.values())),
    )


def normalize_fields(hub: Hub) -> Hub:
    """Normalize status, encoding and numeric fields; address/failover untouched."""
    return replace(
        hub,
        status=normalize_status(hub.status),
        encoding=normalize_encoding(hub.encoding),
        users=normalize_numeric(hub.users),
        shared=normalize_numeric(hub.shared),
        minshare=normalize_numeric(hub.minshare),
        minslots=normalize_numeric(hub.minslots),
        maxhubs=normalize_numeric(hub.maxhubs),
        maxusers=normalize_numeric(hub.maxusers),
        operators=normalize_numeric(hub.operators),
        bots=normalize_numeric(hub.bots),
        infected=normalize_numeric(hub.infected),
    )


def _address_order(address: str) -> tuple[int, str]:
    return (addr.protocol_priority(address), address)


def apply_protocol_rules(hub: Hub) -> Hub | None:
    """Enforce encoding rules; ``None`` if the hub must be filtered out."""
    scheme = addr.scheme_of(hub.address)
    if addr.is_adc_scheme(scheme):
        return replace(hub, encoding=ENCODING_UTF8)
    if addr.is_dc_scheme(scheme):
        if is_encoding_supported(hub.encoding):
            return hub
        return None
    return None


def is_encoding_supported(value: str) -> bool:
    return normalize_encoding(value).lower() in SUPPORTED_ENCODINGS


def hub_attributes(hub: Hub) -> dict[str, str]:
    """Render a hub as ordered XML attributes, omitting empty values."""
    attributes: dict[str, str] = {}
    for column in COLUMNS:
        if column.name == "Failover":
            value = min(hub.failover, key=_address_order) if hub.failover else ""
        else:
            value = str(getattr(hub, FIELD_BY_ATTRIBUTE[column.name]))
        if value:
            attributes[column.name] = value
    return attributes
