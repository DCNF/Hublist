"""Adapter around the external ``dcping`` binary (https://github.com/DCNF/dcping).

``dcping ping`` exit codes: ``0`` = online, ``2`` = the hub answered with an
application error (``Status=Error`` with an ``ErrCode``, e.g. ``226``),
``1`` = offline/transport/protocol failure or invalid usage. The XML line is
parsed whenever present, independently of the exit code.
"""

from __future__ import annotations

import html
import logging
import re
import secrets
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final, Protocol

from ..config import PING_HUBS, PING_NAME_PREFIX, PING_SHARE_BYTES, PING_SLOTS
from ..domain import address as addr
from ..domain.hub import Hub

_HUB_TAG_RE: Final = re.compile(r"<Hub\b([^>]*)>")
_ATTRIBUTE_RE: Final = re.compile(r'([A-Za-z_][A-Za-z0-9_.-]*)\s*=\s*"([^"]*)"')


@dataclass(frozen=True, slots=True)
class PingOutcome:
    """Raw result of one ping: the returned ``<Hub>`` attributes, if any."""

    attributes: Mapping[str, str] | None
    returncode: int


class PingService(Protocol):
    def ping(self, hub: Hub, timeout: float) -> PingOutcome: ...


def _parse_hub_attributes_fallback(text: str) -> dict[str, str] | None:
    """Scan a ``<Hub ...>`` tag tolerantly (dcping repeats attributes such as KP)."""
    match = _HUB_TAG_RE.search(text)
    if match is None:
        return None
    attributes: dict[str, str] = {}
    for name, value in _ATTRIBUTE_RE.findall(match.group(1)):
        attributes.setdefault(name, html.unescape(value))
    return attributes or None


def parse_ping_output(stdout: str) -> dict[str, str] | None:
    text = stdout.strip()
    if not text:
        return None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        # dcping repeats attributes when a hub returns several keyprints
        # (``KP="..." KP="..."``), which is not well-formed XML.
        return _parse_hub_attributes_fallback(text)
    if root.tag == "Hub":
        return dict(root.attrib)
    for element in root.iter("Hub"):
        return dict(element.attrib)
    return None


@dataclass
class DcPingService:
    tool_path: str
    logger: logging.Logger
    name_prefix: str = PING_NAME_PREFIX
    suffix_factory: Callable[[], str] = field(default=lambda: secrets.token_hex(2))

    def command_for(self, hub: Hub) -> list[str]:
        command = [
            self.tool_path,
            "ping",
            hub.address,
            "--out=xml-line",
            f"--hubs={PING_HUBS}",
            f"--slots={PING_SLOTS}",
            f"--share={PING_SHARE_BYTES}",
            f"--name={self.name_prefix}-{self.suffix_factory()}",
        ]
        scheme = addr.scheme_of(hub.address)
        if addr.is_dc_scheme(scheme) and hub.encoding:
            command.append(f"--encoding={hub.encoding}")
        return command

    def ping(self, hub: Hub, timeout: float) -> PingOutcome:
        command = self.command_for(hub)
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            self.logger.debug("  Ping timeout: %s", hub.address)
            return PingOutcome(None, -1)
        except OSError as error:
            self.logger.error("  Ping error: %s", error)
            return PingOutcome(None, -1)
        attributes = parse_ping_output(completed.stdout)
        if attributes is None:
            self.logger.debug(
                "  Ping failed (%d): %s %s",
                completed.returncode,
                hub.address,
                completed.stderr.strip(),
            )
        return PingOutcome(attributes, completed.returncode)
