"""Duplicate grouping, deterministic merge and offline retention rules."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence

from . import address as addr
from .hub import COLUMNS, DATA_RANK, FIELD_BY_ATTRIBUTE, SOURCE_RANK, STATUS_OFFLINE, Hub, Source

IdentityKey = addr.AddressKey

_PLACEHOLDER_RE = re.compile(r"0+(?:\.0+)?%?")


def _value_rank(value: str) -> tuple[int, int]:
    """Tie-break key between equally ranked sources: informative values first.

    Placeholder zeros ("0", "0.0", "0%") lose against real values; longer
    values win over shorter ones.
    """
    return (1 if _PLACEHOLDER_RE.fullmatch(value) else 0, -len(value))


def _candidate_key(member: Hub, value: str) -> tuple[int, int, int, int, str, str]:
    return (
        DATA_RANK[member.source],
        SOURCE_RANK[member.source],
        *_value_rank(value),
        member.address,
        value,
    )


def _representative_key(member: Hub) -> tuple[int, int, int, int, str]:
    return (
        addr.protocol_priority(member.address),
        DATA_RANK[member.source],
        SOURCE_RANK[member.source],
        1 if addr.is_ip_address(member.address) else 0,
        member.address,
    )


class _DisjointSet:
    def __init__(self, size: int) -> None:
        self._parent = list(range(size))

    def find(self, index: int) -> int:
        root = index
        while self._parent[root] != root:
            root = self._parent[root]
        while self._parent[index] != root:
            self._parent[index], index = root, self._parent[index]
        return root

    def union(self, left: int, right: int) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self._parent[right_root] = left_root


def hub_identity_keys(hub: Hub) -> set[IdentityKey]:
    """Address identities of a hub: its own address and its failovers."""
    keys: set[IdentityKey] = set()
    own_key = addr.address_key(hub.address)
    if own_key is not None:
        keys.add(own_key)
    for failover in hub.failover:
        failover_key = addr.address_key(failover)
        if failover_key is not None:
            keys.add(failover_key)
    return keys


def _duplicate_keys(hub: Hub) -> list[tuple[object, ...]]:
    keys: list[tuple[object, ...]] = [("id", key) for key in sorted(hub_identity_keys(hub))]
    scheme = addr.scheme_of(hub.address)
    if addr.is_dc_scheme(scheme) and hub.name and hub.description and hub.encoding:
        keys.append(("nmdc", hub.name, hub.description, hub.encoding))
    return keys


def _sort_key(hub: Hub) -> tuple[int, str]:
    return (addr.protocol_priority(hub.address), hub.address)


def merge_group(members: Sequence[Hub]) -> Hub:
    """Merge duplicate hubs into one.

    The result is independent of the order of ``members``: the group source is
    the best source tag, the representative address is the highest-priority
    address, and each attribute comes from the best-ranked member providing a
    non-empty value.
    """
    group_source = min((member.source for member in members), key=lambda s: SOURCE_RANK[s])
    representative_address = min(members, key=_representative_key).address
    values: dict[str, str] = {}
    for column in COLUMNS:
        if column.name in ("Address", "Failover"):
            continue
        field = FIELD_BY_ATTRIBUTE[column.name]
        candidates = [
            (_candidate_key(member, value), value)
            for member in members
            if (value := str(getattr(member, field)))
        ]
        values[field] = min(candidates)[1] if candidates else ""

    own_identities = {
        key for member in members if (key := addr.address_key(member.address)) is not None
    }
    failovers: dict[IdentityKey, str] = {}
    for member in members:
        for failover in member.failover:
            key = addr.address_key(failover)
            if key is None or key in own_identities:
                continue
            current = failovers.get(key)
            candidate_rank = (addr.protocol_priority(failover), failover)
            if current is None or candidate_rank < (addr.protocol_priority(current), current):
                failovers[key] = failover

    return Hub(
        address=representative_address,
        name=values["name"],
        description=values["description"],
        users=values["users"],
        country=values["country"],
        shared=values["shared"],
        minshare=values["minshare"],
        minslots=values["minslots"],
        maxhubs=values["maxhubs"],
        maxusers=values["maxusers"],
        reliability=values["reliability"],
        rating=values["rating"],
        encoding=values["encoding"],
        software=values["software"],
        website=values["website"],
        email=values["email"],
        asn=values["asn"],
        operators=values["operators"],
        bots=values["bots"],
        infected=values["infected"],
        status=values["status"],
        failover=tuple(sorted(failovers.values())),
        source=group_source,
    )


def group_duplicates(hubs: Sequence[Hub]) -> list[Hub]:
    """Group duplicate hubs transitively and merge each group deterministically."""
    if not hubs:
        return []
    groups = _DisjointSet(len(hubs))
    buckets: dict[tuple[object, ...], int] = {}
    for index, hub in enumerate(hubs):
        for key in _duplicate_keys(hub):
            previous = buckets.get(key)
            if previous is None:
                buckets[key] = index
            else:
                groups.union(index, previous)
    members: dict[int, list[Hub]] = defaultdict(list)
    for index, hub in enumerate(hubs):
        members[groups.find(index)].append(hub)
    merged = [merge_group(group) for group in members.values()]
    merged.sort(key=_sort_key)
    return merged


def collect_offline_identity_keys(hubs: Iterable[Hub]) -> set[IdentityKey]:
    keys: set[IdentityKey] = set()
    for hub in hubs:
        if hub.status == STATUS_OFFLINE:
            keys |= hub_identity_keys(hub)
    return keys


def collect_known_identity_keys(hubs: Iterable[Hub]) -> set[IdentityKey]:
    keys: set[IdentityKey] = set()
    for hub in hubs:
        if hub.source in (Source.OWN, Source.EXTERNAL):
            keys |= hub_identity_keys(hub)
    return keys


def drop_offline_hubs(
    hubs: Iterable[Hub],
    *,
    prev_offline_keys: set[IdentityKey],
    known_keys: set[IdentityKey],
) -> list[Hub]:
    """Drop hubs that were offline in both sessions and are not externally known."""
    kept: list[Hub] = []
    for hub in hubs:
        if hub.status == STATUS_OFFLINE:
            keys = hub_identity_keys(hub)
            if keys & prev_offline_keys and not keys & known_keys:
                continue
        kept.append(hub)
    return kept
