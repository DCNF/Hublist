"""Tests for the I/O adapters: HTTP/local sources and the dcping adapter."""

from __future__ import annotations

import bz2
import email.message
import json
import logging
import urllib.error
from pathlib import Path

import pytest
from hublist.domain.hub import Hub, Source
from hublist.infrastructure import sources
from hublist.infrastructure.dcping import DcPingService, PingOutcome, parse_ping_output
from hublist.infrastructure.sources import HttpSource, LocalFileSource, decode_payload

LOGGER = logging.getLogger("hublist.tests")


class FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            return self._payload
        return self._payload[:size]

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None


def make_source() -> tuple[HttpSource, list[float]]:
    sleep_calls: list[float] = []

    def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)

    source = HttpSource(
        url="https://example.test/hublist.xml",
        source=Source.EXTERNAL,
        logger=LOGGER,
        sleep=fake_sleep,
    )
    return source, sleep_calls


XML_PAYLOAD = b"<Hubs><Hub Address='dchub://a:411' /></Hubs>"


def test_decode_payload_plain_and_bz2() -> None:
    assert decode_payload(XML_PAYLOAD, "label", LOGGER) == XML_PAYLOAD
    compressed = bz2.compress(XML_PAYLOAD)
    assert decode_payload(compressed, "label", LOGGER) == XML_PAYLOAD


def test_decode_payload_rejects_corrupt_bz2() -> None:
    assert decode_payload(b"BZh9not-bz2", "label", LOGGER) is None


def test_decode_payload_rejects_decompression_bomb(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sources, "MAX_PAYLOAD_BYTES", 100)
    compressed = bz2.compress(b"\0" * 500)
    assert decode_payload(compressed, "label", LOGGER) is None


def test_http_source_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sources.urllib.request, "urlopen", lambda request, timeout: FakeResponse(XML_PAYLOAD)
    )
    source, _ = make_source()
    assert source.load() == XML_PAYLOAD


def test_http_source_retries_with_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[int] = []

    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        attempts.append(1)
        if len(attempts) < 3:
            raise urllib.error.URLError("boom")
        return FakeResponse(XML_PAYLOAD)

    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_urlopen)
    source, sleep_calls = make_source()
    assert source.load() == XML_PAYLOAD
    assert len(attempts) == 3
    assert sleep_calls == [1, 2]


def test_http_source_gives_up_after_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        raise urllib.error.URLError("down")

    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_urlopen)
    source, sleep_calls = make_source()
    assert source.load() is None
    assert sleep_calls == [1, 2]


def test_http_source_does_not_retry_client_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        calls.append(1)
        raise urllib.error.HTTPError(
            "https://example.test", 404, "Not Found", email.message.Message(), None
        )

    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_urlopen)
    source, sleep_calls = make_source()
    assert source.load() is None
    assert calls == [1]
    assert sleep_calls == []


def test_http_source_rejects_oversized_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sources, "MAX_PAYLOAD_BYTES", 8)
    monkeypatch.setattr(
        sources.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(b"0123456789abcdef"),
    )
    source, _ = make_source()
    assert source.load() is None


def test_local_source_reads_plain_and_bz2(tmp_path: Path) -> None:
    plain = tmp_path / "plain.xml"
    plain.write_bytes(XML_PAYLOAD)
    assert LocalFileSource(plain, Source.EXTERNAL, LOGGER).load() == XML_PAYLOAD

    compressed = tmp_path / "list.xml.bz2"
    compressed.write_bytes(bz2.compress(XML_PAYLOAD))
    assert LocalFileSource(compressed, Source.INTERNAL, LOGGER).load() == XML_PAYLOAD

    missing = LocalFileSource(tmp_path / "missing.xml", Source.OWN, LOGGER)
    assert missing.load() is None
    assert "(local)" in missing.label


# --- dcping ------------------------------------------------------------------


def test_parse_ping_output_online_json_maps_attributes() -> None:
    stdout = (
        json.dumps(
            {
                "name": "Bounce Heaven",
                "desc": "Music hub",
                "addr": ["dchub://h:411", "dchub://backup:411", "dchub://h:411/"],
                "encoding": "cp1252",
                "website": "https://h.example",
                "email": "admin@h.example",
                "soft": {"name": "FlexHubBeta", "vers": "0.2"},
                "users": 24,
                "share": 74179981459622,
                "kp": ["SHA256/AAA", "SHA256/BBB"],
            }
        )
        + "\n"
    )
    attributes = parse_ping_output(stdout)
    assert attributes is not None
    assert attributes["Address"] == "dchub://h:411"
    assert attributes["Failover"] == "dchub://backup:411"
    assert attributes["Name"] == "Bounce Heaven"
    assert attributes["Description"] == "Music hub"
    assert attributes["Email"] == "admin@h.example"
    assert attributes["Website"] == "https://h.example"
    assert attributes["Encoding"] == "cp1252"
    assert attributes["Software"] == "FlexHubBeta"
    assert attributes["Users"] == "24"
    assert attributes["Shared"] == "74179981459622"
    # Online hubs have no status field in dcping JSON output.
    assert attributes["Status"] == "online"
    assert "KP" not in attributes


def test_parse_ping_output_skips_prefix_failover_candidates() -> None:
    payload = {"addr": ["dchub://h:411", "dchub://h:411/", "nmdcs://h:411"], "users": 1}
    attributes = parse_ping_output(json.dumps(payload))
    assert attributes is not None
    assert attributes["Failover"] == "nmdcs://h:411"


def test_parse_ping_output_offline_and_error_json() -> None:
    offline = parse_ping_output('{"addr": ["dchub://h:411"], "status": "offline"}')
    assert offline == {"Address": "dchub://h:411", "Status": "offline"}

    error = parse_ping_output(
        '{"name": "Luadch", "addr": ["adc://h:7777"], "users": 0, '
        '"status": "error", "errcode": 226}'
    )
    assert error is not None
    assert error["Name"] == "Luadch"
    assert error["Address"] == "adc://h:7777"
    assert error["Users"] == "0"
    assert error["Status"] == "error"
    assert error["ErrCode"] == "226"


@pytest.mark.parametrize(
    "stdout",
    [
        '{"addr": ["dchub://h:411"], "users": 3}\n',
        '\n{"addr": ["dchub://h:411"], "users": 3}\n',
        'warning: log line\n{"addr": ["dchub://h:411"], "users": 3}\n',
    ],
)
def test_parse_ping_output_tolerates_json_wrapped_in_lines(stdout: str) -> None:
    attributes = parse_ping_output(stdout)
    assert attributes is not None
    assert attributes["Address"] == "dchub://h:411"


@pytest.mark.parametrize(
    "stdout",
    ["", "   ", "no json here", "{broken", "{}", '{"other": 1}', "[1, 2]"],
)
def test_parse_ping_output_invalid(stdout: str) -> None:
    assert parse_ping_output(stdout) is None


def make_dc_hub(address: str = "dchub://h:411", encoding: str = "CP1252") -> Hub:
    return Hub(address=address, encoding=encoding, source=Source.EXTERNAL)


def test_dcping_command_for_dc_hub() -> None:
    suffixes = iter(["abcd", "ef01"])
    service = DcPingService(
        tool_path="/usr/bin/dcping",
        logger=LOGGER,
        suffix_factory=lambda: next(suffixes),
    )
    command = service.command_for(make_dc_hub())
    assert command == [
        "/usr/bin/dcping",
        "ping",
        "dchub://h:411",
        "--out=json",
        "--hubs=2",
        "--slots=6",
        "--share=324882100000",
        "--name=DCNF-Hublist-abcd",
        "--encoding=CP1252",
    ]
    assert service.command_for(make_dc_hub()) != command


def test_dcping_command_for_adc_hub_has_no_encoding_flag() -> None:
    service = DcPingService(
        tool_path="/usr/bin/dcping", logger=LOGGER, suffix_factory=lambda: "abcd"
    )
    command = service.command_for(Hub(address="adcs://h:411", encoding="UTF-8"))
    assert not any(argument.startswith("--encoding") for argument in command)


FAKE_DCPING = """#!/usr/bin/env python3
import json
import os
import sys

mode = os.environ.get("FAKE_DCPING_MODE", "online")
log_path = os.environ.get("FAKE_DCPING_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(sys.argv[1:]) + "\\n")

if mode == "online":
    print(json.dumps({"name": "Hub", "addr": ["dchub://h:411"], "users": 3}))
elif mode == "offline":
    print(json.dumps({"addr": ["dchub://h:411"], "status": "offline"}))
    sys.exit(1)
elif mode == "error226":
    print(json.dumps({"addr": ["dchub://h:411"], "status": "error", "errcode": 226}))
    sys.exit(2)
elif mode == "garbage":
    print("not json")
    sys.exit(1)
elif mode == "empty":
    sys.exit(1)
"""


@pytest.fixture
def fake_dcping(tmp_path: Path) -> Path:
    script = tmp_path / "fake-dcping"
    script.write_text(FAKE_DCPING, encoding="utf-8")
    script.chmod(0o755)
    return script


def test_dcping_service_online(
    fake_dcping: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    log_path = tmp_path / "argv.log"
    monkeypatch.setenv("FAKE_DCPING_MODE", "online")
    monkeypatch.setenv("FAKE_DCPING_LOG", str(log_path))
    service = DcPingService(
        tool_path=str(fake_dcping), logger=LOGGER, suffix_factory=lambda: "beef"
    )
    outcome = service.ping(make_dc_hub(), timeout=5)
    assert outcome.returncode == 0
    assert outcome.attributes is not None
    assert outcome.attributes["Status"] == "online"
    assert outcome.attributes["Name"] == "Hub"
    recorded = json.loads(log_path.read_text(encoding="utf-8").strip())
    assert recorded[0] == "ping"
    assert "--out=json" in recorded
    assert "--name=DCNF-Hublist-beef" in recorded


def test_dcping_service_offline_json_exit_code_one(
    fake_dcping: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_DCPING_MODE", "offline")
    service = DcPingService(tool_path=str(fake_dcping), logger=LOGGER)
    outcome = service.ping(make_dc_hub(), timeout=5)
    assert outcome.returncode == 1
    assert outcome.attributes is not None
    assert outcome.attributes["Status"] == "offline"


def test_dcping_service_error_226_exit_code_two(
    fake_dcping: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_DCPING_MODE", "error226")
    service = DcPingService(tool_path=str(fake_dcping), logger=LOGGER)
    outcome = service.ping(make_dc_hub(), timeout=5)
    assert outcome.returncode == 2
    assert outcome.attributes is not None
    assert outcome.attributes["Status"] == "error"
    assert outcome.attributes["ErrCode"] == "226"


def test_dcping_service_garbage_and_empty(
    fake_dcping: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = DcPingService(tool_path=str(fake_dcping), logger=LOGGER)
    monkeypatch.setenv("FAKE_DCPING_MODE", "garbage")
    assert service.ping(make_dc_hub(), timeout=5).attributes is None
    monkeypatch.setenv("FAKE_DCPING_MODE", "empty")
    outcome: PingOutcome = service.ping(make_dc_hub(), timeout=5)
    assert outcome.attributes is None
    assert outcome.returncode == 1


def test_dcping_service_missing_binary(tmp_path: Path) -> None:
    service = DcPingService(tool_path=str(tmp_path / "missing"), logger=LOGGER)
    outcome = service.ping(make_dc_hub(), timeout=5)
    assert outcome == PingOutcome(None, -1)
