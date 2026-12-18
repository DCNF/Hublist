"""Operational configuration: sources, defaults and hublist metadata."""

from __future__ import annotations

from typing import Final

OWN_HUBLIST: Final = "https://dcnf.github.io/Hublist/ownDataHublist.xml"
INTERNAL_HUBLIST: Final = "https://dcnf.github.io/Hublist/hublist.xml.bz2"

EXTERNAL_HUBLISTS: Final[tuple[str, ...]] = (
    "https://www.te-home.net/?do=hublist&get=hublist.xml",
    "https://dchublist.org/hublist.xml.bz2",
    "https://dchublist.ru/hublist.xml.bz2",
    "https://dchublist.biz/?do=hublist.xml.bz2",
    "https://hublist.pwiam.com/hublist.xml",
    "https://dchublists.com/?do=hublist&get=hublist.xml.bz2",
)

LOCAL_HUBLISTS: Final[tuple[str, ...]] = ()

DEFAULT_TIMEOUT: Final = 10
MAX_CONCURRENT_PINGS: Final = 5
PING_TIMEOUT: Final = 15

DEFAULT_OUTPUT: Final = "hublist.xml"
GENERATED_FORMAT: Final = "%Y-%m-%d %H:%M:%S"

HUBLIST_NAME: Final = "The DCNF Hublist"
HUBLIST_ADDRESS: Final = "https://dcnf.github.io/Hublist/"

PING_NAME_PREFIX: Final = "DCNF-Hublist"
PING_SHARE_BYTES: Final = 324_882_100_000
PING_HUBS: Final = 2
PING_SLOTS: Final = 6

MAX_PAYLOAD_BYTES: Final = 64 * 1024 * 1024
MAX_DOWNLOAD_RETRIES: Final = 3
USER_AGENT: Final = "HublistAggregator/2.0"
BZ2_COMPRESS_LEVEL: Final = 9
