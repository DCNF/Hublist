"""Adapter around the external ``dcping`` binary (https://github.com/DCNF/dcping).

``dcping ping --out=json`` prints one JSON object per address. Online hubs
have no ``status`` field; failures carry ``"status": "offline"`` or
``"status": "error"`` (with an optional ``errcode``). Exit codes are only a
summary (``0`` all online, ``2`` hub protocol error, ``1`` offline/transport
failure) and are kept as a fallback.
"""

from __future__ import annotations

import json
import logging
import secrets
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from ..config import PING_HUBS, PING_NAME_PREFIX, PING_SHARE_BYTES, PING_SLOTS
from ..domain import address as addr
from ..domain.hub import Hub


@dataclass(frozen=True, slots=True)
class PingOutcome:
    """Raw result of one ping: the returned hub attributes, if any."""

    attributes: Mapping[str, str] | None
    returncode: int


class PingService(Protocol):
    def ping(self, hub: Hub, timeout: float) -> PingOutcome: ...


def _load_json_object(text: str) -> Mapping[str, object] | None:
    for candidate in (text, *text.splitlines()):
        candidate = candidate.strip()
        if not candidate.startswith("{"):
            continue
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _pick_failover(primary: str, candidates: list[str]) -> str:
    for candidate in candidates:
        if candidate == primary:
            continue
        if primary.startswith(candidate) or candidate.startswith(primary):
            continue
        return candidate
    return ""


def _as_text(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value.strip() if isinstance(value, str) else ""


def _as_number(payload: Mapping[str, object], key: str) -> int | None:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _hub_attributes(payload: Mapping[str, object]) -> dict[str, str]:
    """Map a dcping JSON object to hub list attribute names."""
    attributes: dict[str, str] = {}
    addresses = payload.get("addr")
    if isinstance(addresses, list):
        strings = [item.strip() for item in addresses if isinstance(item, str) and item.strip()]
        if strings:
            attributes["Address"] = strings[0]
            failover = _pick_failover(strings[0], strings[1:])
            if failover:
                attributes["Failover"] = failover
    for key, attribute in (
        ("name", "Name"),
        ("desc", "Description"),
        ("email", "Email"),
        ("website", "Website"),
        ("encoding", "Encoding"),
    ):
        value = _as_text(payload, key)
        if value:
            attributes[attribute] = value
    software = payload.get("soft")
    if isinstance(software, Mapping):
        name = _as_text(software, "name")
        if name:
            attributes["Software"] = name
    users = _as_number(payload, "users")
    if users is not None:
        attributes["Users"] = str(users)
    share = _as_number(payload, "share")
    if share:
        attributes["Shared"] = str(share)
    errcode = _as_number(payload, "errcode")
    if errcode:
        attributes["ErrCode"] = str(errcode)
    attributes["Status"] = _as_text(payload, "status") or "online"
    return attributes


def parse_ping_output(stdout: str) -> dict[str, str] | None:
    payload = _load_json_object(stdout.strip())
    if payload is None:
        return None
    if not any(key in payload for key in ("addr", "name", "status", "errcode")):
        return None
    return _hub_attributes(payload)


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
            "--out=json",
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
