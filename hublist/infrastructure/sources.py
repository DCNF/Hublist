"""Hub list sources: HTTP download with retries and local files."""

from __future__ import annotations

import bz2
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ..config import MAX_DOWNLOAD_RETRIES, MAX_PAYLOAD_BYTES, USER_AGENT
from ..domain.hub import Source

BZ2_MAGIC = b"BZh"


class HubSource(Protocol):
    @property
    def label(self) -> str: ...

    @property
    def source(self) -> Source: ...

    def load(self) -> bytes | None: ...


def decode_payload(raw: bytes, label: str, logger: logging.Logger) -> bytes | None:
    """Decompress a bz2 payload if needed, with a bounded output size."""
    if not raw.startswith(BZ2_MAGIC):
        return raw
    decompressor = bz2.BZ2Decompressor()
    try:
        data = decompressor.decompress(raw, max_length=MAX_PAYLOAD_BYTES + 1)
    except OSError as error:
        logger.error("  BZ2 decompression error for %s: %s", label, error)
        return None
    if len(data) > MAX_PAYLOAD_BYTES:
        logger.error("  Payload too large after decompression: %s", label)
        return None
    return data


@dataclass
class HttpSource:
    url: str
    source: Source
    logger: logging.Logger
    timeout: float = 10
    max_retries: int = MAX_DOWNLOAD_RETRIES
    sleep: Callable[[float], None] = field(default=time.sleep)

    @property
    def label(self) -> str:
        return self.url

    def load(self) -> bytes | None:
        for attempt in range(self.max_retries):
            try:
                request = urllib.request.Request(self.url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = response.read(MAX_PAYLOAD_BYTES + 1)
                if len(raw) > MAX_PAYLOAD_BYTES:
                    self.logger.error("  Payload too large: %s", self.url)
                    return None
                return decode_payload(raw, self.url, self.logger)
            except urllib.error.HTTPError as error:
                if 400 <= error.code < 500:
                    self.logger.error("  HTTP %d for %s (not retrying)", error.code, self.url)
                    return None
                self._retry(attempt, f"HTTP {error.code}")
            except (urllib.error.URLError, OSError) as error:
                self._retry(attempt, str(error))
        return None

    def _retry(self, attempt: int, reason: str) -> None:
        if attempt < self.max_retries - 1:
            wait = 2**attempt
            self.logger.info(
                "  Retry %d/%d in %ds (%s)", attempt + 1, self.max_retries, wait, reason
            )
            self.sleep(wait)
        else:
            self.logger.error("  Failed after %d attempts: %s", self.max_retries, reason)


@dataclass
class LocalFileSource:
    path: Path
    source: Source
    logger: logging.Logger

    @property
    def label(self) -> str:
        return f"{self.path} (local)"

    def load(self) -> bytes | None:
        try:
            raw = self.path.read_bytes()
        except OSError as error:
            self.logger.error("  Error: %s", error)
            return None
        if len(raw) > MAX_PAYLOAD_BYTES:
            self.logger.error("  File too large: %s", self.path)
            return None
        return decode_payload(raw, str(self.path), self.logger)
