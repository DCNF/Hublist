"""Command line interface for the hublist aggregator."""

from __future__ import annotations

import argparse
import logging
import shutil
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .application.pipeline import NoSourcesError, build_hublist
from .config import (
    DEFAULT_OUTPUT,
    DEFAULT_TIMEOUT,
    EXTERNAL_HUBLISTS,
    GENERATED_FORMAT,
    INTERNAL_HUBLIST,
    LOCAL_HUBLISTS,
    MAX_CONCURRENT_PINGS,
    OWN_HUBLIST,
    PING_TIMEOUT,
)
from .domain.hub import Source
from .infrastructure.dcping import DcPingService, PingService
from .infrastructure.sources import HttpSource, HubSource, LocalFileSource
from .infrastructure.xml_codec import write_outputs


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Aggregate and clean DC++ hub lists")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--ping-tool", help="Path to ping tool for hub verification")
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help=f"Network timeout in seconds (default: {DEFAULT_TIMEOUT})",
    )
    parser.add_argument(
        "--no-ping",
        action="store_true",
        help="Skip hub verification even if ping tool is available",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        help=f"Output XML file (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--max-ping-workers",
        type=int,
        default=MAX_CONCURRENT_PINGS,
        help=f"Maximum concurrent ping workers (default: {MAX_CONCURRENT_PINGS})",
    )
    parser.add_argument(
        "--ping-timeout",
        type=int,
        default=PING_TIMEOUT,
        help=f"Ping timeout in seconds (default: {PING_TIMEOUT})",
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable verbose output")
    parser.add_argument(
        "--skip-unchanged",
        action="store_true",
        help="Keep the existing XML file when the hub payload is unchanged",
    )
    parser.add_argument(
        "--own-file",
        help="Read the own hub list from a local file instead of the configured URL",
    )
    parser.add_argument(
        "--internal-file",
        help="Read the previously published hub list from a local file instead of the URL",
    )
    return parser.parse_args(argv)


def configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
    )


def build_sources(args: argparse.Namespace, logger: logging.Logger) -> list[HubSource]:
    timeout = float(args.timeout)
    sources: list[HubSource] = []
    if args.own_file:
        sources.append(LocalFileSource(Path(args.own_file), Source.OWN, logger))
    else:
        sources.append(HttpSource(OWN_HUBLIST, Source.OWN, logger, timeout=timeout))
    if args.internal_file:
        sources.append(LocalFileSource(Path(args.internal_file), Source.INTERNAL, logger))
    else:
        sources.append(HttpSource(INTERNAL_HUBLIST, Source.INTERNAL, logger, timeout=timeout))
    for url in EXTERNAL_HUBLISTS:
        sources.append(HttpSource(url, Source.EXTERNAL, logger, timeout=timeout))
    for local_file in LOCAL_HUBLISTS:
        sources.append(LocalFileSource(Path(local_file), Source.EXTERNAL, logger))
    return sources


def build_pinger(args: argparse.Namespace, logger: logging.Logger) -> PingService | None:
    if not args.ping_tool or args.no_ping:
        return None
    tool = str(args.ping_tool)
    if shutil.which(tool) is None:
        raise FileNotFoundError(f"ping tool not found: {tool}")
    return DcPingService(tool_path=tool, logger=logger)


def run(
    args: argparse.Namespace,
    sources: Sequence[HubSource],
    pinger: PingService | None,
    *,
    logger: logging.Logger,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    logger.info("=== Hublist Aggregator ===")
    logger.info("Timeout: %ds", args.timeout)
    if pinger is not None:
        logger.info("Ping tool: %s", args.ping_tool)
        logger.info("Ping workers: %d", args.max_ping_workers)
        logger.info("Ping timeout: %ds", args.ping_timeout)
    else:
        logger.info("Ping verification: Disabled")
    logger.info("")
    logger.info("Downloading hub lists...")
    try:
        result = build_hublist(
            sources,
            pinger=pinger,
            max_ping_workers=args.max_ping_workers,
            ping_timeout=args.ping_timeout,
            logger=logger,
        )
    except NoSourcesError:
        logger.error("Error: No hub lists could be loaded!")
        return 1

    output_path = Path(args.output)
    bz2_path = output_path.with_name(output_path.name + ".bz2")
    generated = clock().strftime(GENERATED_FORMAT)
    logger.info("\nGenerating %s...", output_path)
    rewritten = write_outputs(
        output_path, result.hubs, generated, skip_unchanged=args.skip_unchanged
    )
    if not rewritten:
        logger.info("  Unchanged: existing files kept")
    logger.info("Generating %s...", bz2_path)
    logger.info("\n=== Done ===")
    logger.info("Output files: %s, %s", output_path, bz2_path)
    logger.info("Total hubs: %d", len(result.hubs))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging(args.verbose)
    logger = logging.getLogger("hublist")
    try:
        pinger = build_pinger(args, logger)
    except FileNotFoundError as error:
        logger.error("Error: %s", error)
        return 1
    sources = build_sources(args, logger)
    return run(args, sources, pinger, logger=logger)
