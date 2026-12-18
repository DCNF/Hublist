"""Hub list build pipeline: load, normalize, deduplicate, ping, retain, sort."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

from ..domain import address as addr
from ..domain.dedup import (
    collect_known_identity_keys,
    drop_offline_hubs,
    group_duplicates,
    hub_identity_keys,
)
from ..domain.hub import (
    STATUS_ERROR,
    STATUS_OFFLINE,
    STATUS_ONLINE,
    Hub,
    Source,
    apply_protocol_rules,
    hub_from_attributes,
    is_encoding_supported,
    normalize_fields,
    normalize_hub,
)
from ..infrastructure.dcping import PingOutcome, PingService
from ..infrastructure.sources import HubSource
from ..infrastructure.xml_codec import XmlDecodeError, read_hubs


class NoSourcesError(RuntimeError):
    """Raised when no hub list could be loaded."""


@dataclass(slots=True)
class BuildStats:
    downloaded: int = 0
    failed: int = 0
    parsed_hubs: int = 0
    unique_hubs: int = 0
    online: int = 0
    offline: int = 0
    removed: int = 0


@dataclass(slots=True)
class BuildResult:
    hubs: list[Hub]
    stats: BuildStats


def _final_sort_key(hub: Hub) -> tuple[int, str]:
    return (addr.protocol_priority(hub.address), hub.address)


def build_hublist(
    sources: Sequence[HubSource],
    *,
    pinger: PingService | None,
    max_ping_workers: int,
    ping_timeout: float,
    logger: logging.Logger,
) -> BuildResult:
    stats = BuildStats()
    payloads: list[tuple[HubSource, bytes]] = []
    for source in sources:
        logger.info("  %s", source.label)
        payload = source.load()
        if payload is None:
            stats.failed += 1
            logger.info("    Failed")
            continue
        stats.downloaded += 1
        payloads.append((source, payload))
        logger.info("    Success")
    if not payloads:
        raise NoSourcesError("no hub list could be loaded")

    logger.info("\nParsing %d hub lists...", len(payloads))
    all_hubs: list[Hub] = []
    prev_offline_keys: set[addr.AddressKey] = set()
    for source, payload in payloads:
        try:
            raw_hubs = read_hubs(payload)
        except XmlDecodeError as error:
            stats.failed += 1
            logger.error("  XML parse error in %s: %s", source.label, error)
            continue
        for attributes in raw_hubs:
            hub = normalize_hub(hub_from_attributes(attributes, source=source.source))
            if hub is None:
                logger.debug(
                    "  Skipping hub with invalid address: %s", attributes.get("Address", "")
                )
                continue
            prepared = apply_protocol_rules(hub)
            if prepared is None:
                logger.debug("  Skipping hub with unsupported encoding: %s", hub.address)
                continue
            if source.source is Source.INTERNAL and prepared.status == STATUS_OFFLINE:
                prev_offline_keys |= hub_identity_keys(prepared)
            all_hubs.append(prepared)
    stats.parsed_hubs = len(all_hubs)
    logger.info("Found %d hubs total", len(all_hubs))

    logger.info("\nAggregating and merging duplicates...")
    unique_hubs = group_duplicates(all_hubs)
    stats.unique_hubs = len(unique_hubs)
    logger.info("Aggregated to %d unique hubs", len(unique_hubs))

    removed = 0
    if pinger is None:
        logger.info("\nProcessing hubs (no ping verification)...")
        clean_hubs = unique_hubs
        logger.info("  Processed: %d hubs", len(clean_hubs))
    else:
        logger.info("\nPinging %d unique hubs...", len(unique_hubs))
        verified, removed_by_ping = _verify_hubs(
            unique_hubs,
            pinger,
            max_workers=max_ping_workers,
            timeout=ping_timeout,
            logger=logger,
        )
        logger.info("\nRe-aggregating after ping...")
        final_hubs = group_duplicates(verified)
        online_after_ping = sum(1 for hub in final_hubs if hub.status == STATUS_ONLINE)
        offline_after_ping = sum(1 for hub in final_hubs if hub.status == STATUS_OFFLINE)
        logger.info(
            "  Verified: %d hubs (Online: %d, Offline: %d, other: %d), removed by ping: %d",
            len(final_hubs),
            online_after_ping,
            offline_after_ping,
            len(final_hubs) - online_after_ping - offline_after_ping,
            removed_by_ping,
        )
        known_keys = collect_known_identity_keys(final_hubs)
        clean_hubs = drop_offline_hubs(
            final_hubs,
            prev_offline_keys=prev_offline_keys,
            known_keys=known_keys,
        )
        removed = removed_by_ping + (len(final_hubs) - len(clean_hubs))
        online = sum(1 for hub in clean_hubs if hub.status != STATUS_OFFLINE)
        logger.info(
            "  Added to list: %d (Online: %d, Offline: %d)",
            len(clean_hubs),
            online,
            len(clean_hubs) - online,
        )
        logger.info("  Removed: %d", removed)

    final_hubs = sorted(clean_hubs, key=_final_sort_key)
    stats.online = sum(1 for hub in final_hubs if hub.status != STATUS_OFFLINE)
    stats.offline = len(final_hubs) - stats.online
    stats.removed = removed
    logger.info("\nFinal list: %d unique hubs", len(final_hubs))
    return BuildResult(hubs=final_hubs, stats=stats)


def ping_hubs(
    hubs: Sequence[Hub],
    pinger: PingService,
    *,
    max_workers: int,
    timeout: float,
    logger: logging.Logger,
) -> list[tuple[Hub, PingOutcome]]:
    """Ping hubs concurrently, returning results in submission order."""
    workers = max(1, max_workers)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(pinger.ping, hub, timeout) for hub in hubs]
        results: list[tuple[Hub, PingOutcome]] = []
        for hub, future in zip(hubs, futures, strict=True):
            try:
                outcome = future.result()
            except Exception as error:
                logger.error("  Ping error for %s: %s", hub.address, error)
                outcome = PingOutcome(None, -1)
            results.append((hub, outcome))
    return results


def _verify_hubs(
    hubs: Sequence[Hub],
    pinger: PingService,
    *,
    max_workers: int,
    timeout: float,
    logger: logging.Logger,
) -> tuple[list[Hub], int]:
    kept: list[Hub] = []
    removed = 0
    for hub, outcome in ping_hubs(
        hubs, pinger, max_workers=max_workers, timeout=timeout, logger=logger
    ):
        processed = apply_ping_outcome(hub, outcome, logger=logger)
        if processed is None:
            removed += 1
        else:
            kept.append(processed)
    return kept, removed


def apply_ping_outcome(hub: Hub, outcome: PingOutcome, *, logger: logging.Logger) -> Hub | None:
    """Apply one ping result to a hub; ``None`` means the hub must be dropped."""
    if outcome.attributes is None:
        return replace(hub, status=STATUS_OFFLINE)
    raw_pinged = hub_from_attributes(outcome.attributes, source=hub.source)
    pinged = normalize_hub(raw_pinged)
    if pinged is None:
        pinged = replace(normalize_fields(raw_pinged), address=hub.address)
    if pinged.status == STATUS_ONLINE:
        return _merge_live_hub(hub, pinged, status=STATUS_ONLINE)
    if pinged.status == STATUS_OFFLINE:
        return replace(hub, status=STATUS_OFFLINE)
    if pinged.status == STATUS_ERROR:
        err_code = outcome.attributes.get("ErrCode", "").strip()
        if err_code == "226":
            logger.debug("  Dropping full hub (ErrCode 226): %s", hub.address)
            return None
        logger.debug("  Ping error for %s (ErrCode %s)", hub.address, err_code or "?")
        return _merge_live_hub(hub, pinged, status=STATUS_ERROR)
    logger.debug(
        "  Unexpected ping status %r for %s; keeping previous status", pinged.status, hub.address
    )
    return hub


def _prefer_pinged(pinged: Hub, original: Hub, field: str) -> str:
    live = str(getattr(pinged, field))
    return live if live else str(getattr(original, field))


def _pick_encoding(pinged: Hub, original: Hub) -> str:
    """dcping encoding wins when it is a supported NMDC label, otherwise ignored."""
    if pinged.encoding and is_encoding_supported(pinged.encoding):
        return pinged.encoding
    return original.encoding


def _merge_live_hub(original: Hub, pinged: Hub, *, status: str) -> Hub:
    """dcping values take priority: every non-empty pinged attribute overrides.

    Aggregated values are only used as fallback for attributes the pinger did
    not report.
    """
    own_key = addr.address_key(pinged.address)
    failovers: dict[addr.AddressKey, str] = {}
    for candidate in (*original.failover, *pinged.failover):
        key = addr.address_key(candidate)
        if key is None or key == own_key:
            continue
        current = failovers.get(key)
        candidate_rank = (addr.protocol_priority(candidate), candidate)
        if current is None or candidate_rank < (addr.protocol_priority(current), current):
            failovers[key] = candidate
    return Hub(
        address=pinged.address,
        name=_prefer_pinged(pinged, original, "name"),
        description=_prefer_pinged(pinged, original, "description"),
        users=_prefer_pinged(pinged, original, "users"),
        country=_prefer_pinged(pinged, original, "country"),
        shared=_prefer_pinged(pinged, original, "shared"),
        minshare=_prefer_pinged(pinged, original, "minshare"),
        minslots=_prefer_pinged(pinged, original, "minslots"),
        maxhubs=_prefer_pinged(pinged, original, "maxhubs"),
        maxusers=_prefer_pinged(pinged, original, "maxusers"),
        reliability=_prefer_pinged(pinged, original, "reliability"),
        rating=_prefer_pinged(pinged, original, "rating"),
        encoding=_pick_encoding(pinged, original),
        software=_prefer_pinged(pinged, original, "software"),
        website=_prefer_pinged(pinged, original, "website"),
        email=_prefer_pinged(pinged, original, "email"),
        asn=_prefer_pinged(pinged, original, "asn"),
        operators=_prefer_pinged(pinged, original, "operators"),
        bots=_prefer_pinged(pinged, original, "bots"),
        infected=_prefer_pinged(pinged, original, "infected"),
        status=status,
        failover=tuple(sorted(failovers.values())),
        source=original.source,
    )
