"""Tests for the application pipeline, the CLI and the public entry point."""

from __future__ import annotations

import bz2
import logging
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hublist import cli
from hublist.application.pipeline import (
    NoSourcesError,
    apply_ping_outcome,
    build_hublist,
)
from hublist.domain.hub import Hub, Source, hub_from_attributes
from hublist.infrastructure.dcping import PingOutcome
from hublist.infrastructure.sources import LocalFileSource
from hublist.infrastructure.xml_codec import render_hublist

LOGGER = logging.getLogger("hublist.tests")
ROOT = Path(__file__).resolve().parent.parent


@dataclass
class FakeSource:
    label: str
    source: Source
    payload: bytes | None

    def load(self) -> bytes | None:
        return self.payload


class FakePinger:
    """Deterministic ping service with optional per-address outcomes/delays."""

    def __init__(
        self,
        outcomes: Mapping[str, PingOutcome] | None = None,
        delays: Mapping[str, float] | None = None,
    ) -> None:
        self.outcomes = dict(outcomes or {})
        self.delays = dict(delays or {})
        self.calls: list[str] = []

    def ping(self, hub: Hub, timeout: float) -> PingOutcome:
        self.calls.append(hub.address)
        delay = self.delays.get(hub.address)
        if delay:
            time.sleep(delay)
        if hub.address in self.outcomes:
            return self.outcomes[hub.address]
        return PingOutcome(
            {
                "Address": hub.address,
                "Name": hub.name,
                "Status": "Online",
                "Users": hub.users,
                "Encoding": hub.encoding,
            },
            0,
        )


def xml_doc(*hubs: dict[str, str]) -> bytes:
    root = ET.Element("Hubs")
    for attributes in hubs:
        ET.SubElement(root, "Hub", attributes)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def build(
    sources: Sequence[FakeSource],
    *,
    pinger: FakePinger | None = None,
) -> list[Hub]:
    result = build_hublist(
        sources,
        pinger=pinger,
        max_ping_workers=4,
        ping_timeout=1,
        logger=LOGGER,
    )
    return result.hubs


def online_hub(address: str, name: str, **extra: str) -> dict[str, str]:
    return {"Address": address, "Name": name, "Encoding": "UTF-8", "Status": "Online", **extra}


# --- pipeline ----------------------------------------------------------------


def test_build_without_sources_raises() -> None:
    with pytest.raises(NoSourcesError):
        build([FakeSource("broken", Source.EXTERNAL, None)])


def test_build_parses_filters_dedups_and_sorts() -> None:
    sources = [
        FakeSource("own", Source.OWN, xml_doc(online_hub("dchub://own:411", "Own"))),
        FakeSource(
            "ext",
            Source.EXTERNAL,
            xml_doc(
                online_hub("dchub://a:411", "A", Users="2"),
                online_hub("dchub://a:411", "A", Users="3"),
                {"Address": "dchub://bad:411", "Name": "Bad", "Encoding": "UTF-16"},
                {"Address": "dchub://broken:abc", "Name": "Broken", "Encoding": "UTF-8"},
                {"Address": "adcs://adc:9111", "Name": "ADC"},
            ),
        ),
        FakeSource("badxml", Source.EXTERNAL, b"<Hubs><Hub"),
    ]
    result = build_hublist(sources, pinger=None, max_ping_workers=1, ping_timeout=1, logger=LOGGER)
    addresses = [hub.address for hub in result.hubs]
    assert addresses == [
        "adcs://adc:9111",
        "dchub://a:411",
        "dchub://own:411",
    ]
    assert result.stats.downloaded == 3
    assert result.stats.parsed_hubs == 4
    assert result.stats.unique_hubs == 3
    assert result.stats.failed == 1
    adc = result.hubs[0]
    assert adc.encoding == "UTF-8"


def test_ping_online_merges_live_data_and_preserves_metadata() -> None:
    sources = [
        FakeSource(
            "ext",
            Source.EXTERNAL,
            xml_doc(
                {
                    "Address": "dchub://h:411",
                    "Name": "Old name",
                    "Description": "Old desc",
                    "Users": "5",
                    "Country": "Poland",
                    "Minshare": "0",
                    "Encoding": "CP1252",
                    "ASN": "OVH",
                    "Status": "Online",
                }
            ),
        )
    ]
    outcome = PingOutcome(
        {
            "Address": "dchub://h:411",
            "Name": "Live name",
            "Description": "",
            "Users": "99",
            "Shared": "123456789",
            "Status": "Online",
            "Failover": "dchub://backup:411",
        },
        0,
    )
    hubs = build(sources, pinger=FakePinger({"dchub://h:411": outcome}))
    assert len(hubs) == 1
    hub = hubs[0]
    assert hub.name == "Live name"
    assert hub.description == "Old desc"
    assert hub.users == "99"
    assert hub.shared == "123456789"
    assert hub.country == "Poland"
    assert hub.asn == "OVH"
    assert hub.minshare == "0"
    # Encoding invariant: the ping did not provide an encoding, keep the previous one.
    assert hub.encoding == "CP1252"
    assert hub.status == "Online"
    assert hub.failover == ("dchub://backup:411",)


def test_ping_values_override_aggregated_attributes_and_empty_fall_back() -> None:
    sources = [
        FakeSource(
            "ext",
            Source.EXTERNAL,
            xml_doc(
                {
                    "Address": "dchub://h:411",
                    "Name": "Aggregated",
                    "Country": "Poland",
                    "ASN": "OVH SAS",
                    "Encoding": "CP1252",
                    "Status": "Online",
                }
            ),
        )
    ]
    outcome = PingOutcome(
        {
            "Address": "dchub://h:411",
            "Name": "Live name",
            "Country": "Latvia",
            "ASN": "",
            "Encoding": "CP 1250",
            "Status": "Online",
        },
        0,
    )
    hub = build(sources, pinger=FakePinger({"dchub://h:411": outcome}))[0]
    assert hub.name == "Live name"
    assert hub.country == "Latvia"
    assert hub.encoding == "CP1250"
    assert hub.asn == "OVH SAS"


def test_ping_invalid_encoding_is_ignored() -> None:
    sources = [
        FakeSource(
            "ext",
            Source.EXTERNAL,
            xml_doc({"Address": "dchub://h:411", "Encoding": "CP1252", "Status": "Online"}),
        )
    ]
    outcome = PingOutcome(
        {"Address": "dchub://h:411", "Encoding": "UTF8MB4", "Status": "Online"}, 0
    )
    hub = build(sources, pinger=FakePinger({"dchub://h:411": outcome}))[0]
    assert hub.encoding == "CP1252"


def test_ping_online_adc_encoding_comes_from_dcping_with_fallback() -> None:
    sources = [
        FakeSource(
            "ext",
            Source.EXTERNAL,
            xml_doc({"Address": "adcs://h:411", "Name": "N", "Status": "Online"}),
        )
    ]
    pinged = PingOutcome({"Address": "adcs://h:411", "Status": "Online", "Encoding": "CP1252"}, 0)
    hub = build(sources, pinger=FakePinger({"adcs://h:411": pinged}))[0]
    assert hub.encoding == "CP1252"

    without_encoding = PingOutcome({"Address": "adcs://h:411", "Status": "Online"}, 0)
    hub = build(sources, pinger=FakePinger({"adcs://h:411": without_encoding}))[0]
    assert hub.encoding == "UTF-8"


def test_ping_error_226_drops_hub_and_other_errors_set_error_status() -> None:
    sources = [
        FakeSource(
            "ext",
            Source.EXTERNAL,
            xml_doc(
                online_hub("dchub://full:411", "Full"),
                online_hub("dchub://nick:411", "Nick"),
            ),
        )
    ]
    pinger = FakePinger(
        {
            "dchub://full:411": PingOutcome(
                {"Address": "dchub://full:411", "Status": "Error", "ErrCode": "226"}, 2
            ),
            "dchub://nick:411": PingOutcome(
                {
                    "Address": "dchub://nick:411",
                    "Name": "Live name",
                    "Status": "Error",
                    "ErrCode": "222",
                },
                2,
            ),
        }
    )
    hubs = build(sources, pinger=pinger)
    assert [hub.address for hub in hubs] == ["dchub://nick:411"]
    assert hubs[0].status == "Error"
    # Live attributes returned by dcping still override the aggregated ones.
    assert hubs[0].name == "Live name"


def test_ping_error_226_with_exit_code_two_drops_hub() -> None:
    sources = [
        FakeSource(
            "ext",
            Source.EXTERNAL,
            xml_doc(online_hub("dchub://full:411", "Full")),
        )
    ]
    pinger = FakePinger(
        {
            "dchub://full:411": PingOutcome(
                {"Address": "dchub://full:411", "Status": "Error", "ErrCode": "226"}, 2
            )
        }
    )
    assert build(sources, pinger=pinger) == []


def test_ping_offline_and_unparseable_mark_hub_offline() -> None:
    sources = [
        FakeSource(
            "ext",
            Source.EXTERNAL,
            xml_doc(
                online_hub("dchub://off:411", "Off"),
                online_hub("dchub://dead:411", "Dead"),
            ),
        )
    ]
    pinger = FakePinger(
        {
            "dchub://off:411": PingOutcome({"Address": "dchub://off:411", "Status": "Offline"}, 1),
            "dchub://dead:411": PingOutcome(None, 1),
        }
    )
    hubs = build(sources, pinger=pinger)
    assert {hub.address: hub.status for hub in hubs} == {
        "dchub://off:411": "Offline",
        "dchub://dead:411": "Offline",
    }


def test_retention_only_applies_with_ping_and_respects_external_sources() -> None:
    internal = FakeSource(
        "internal",
        Source.INTERNAL,
        xml_doc(
            {
                "Address": "dchub://gone:411",
                "Name": "Gone",
                "Encoding": "UTF-8",
                "Status": "Offline",
            },
            {
                "Address": "dchub://known:411",
                "Name": "Known",
                "Encoding": "UTF-8",
                "Status": "Offline",
            },
        ),
    )
    external = FakeSource(
        "external",
        Source.EXTERNAL,
        xml_doc(online_hub("dchub://known:411", "Known")),
    )
    pinger_offline = FakePinger(
        {
            "dchub://gone:411": PingOutcome(
                {"Address": "dchub://gone:411", "Status": "Offline"}, 1
            ),
            "dchub://known:411": PingOutcome(None, 1),
        }
    )

    # Without ping the retention rule is not applied: both offline hubs stay.
    no_ping_addresses = {hub.address for hub in build([internal, external])}
    assert no_ping_addresses == {"dchub://gone:411", "dchub://known:411"}

    with_ping_addresses = {
        hub.address for hub in build([internal, external], pinger=pinger_offline)
    }
    assert with_ping_addresses == {"dchub://known:411"}


def test_build_is_deterministic_with_shuffled_sources_and_ping_completion() -> None:
    payloads = [
        xml_doc(
            online_hub("dchub://one:411", "One", Description="D1", Users="1"),
            online_hub("dchub://dup:411", "Dup", Description="From A", Users="10"),
            online_hub("dchub://fo-a:411", "FO", Failover="dchub://fo-b:411"),
        ),
        xml_doc(
            online_hub("dchub://dup:411", "Dup", Description="From B", Users="20"),
            online_hub("dchub://fo-b:411", "FO B"),
            online_hub("dchub://two:411", "Two"),
        ),
    ]
    tags = [Source.OWN, Source.EXTERNAL]

    def make_sources(order: Sequence[int]) -> list[FakeSource]:
        return [FakeSource(f"s{index}", tags[index], payloads[index]) for index in order]

    addresses = ["dchub://one:411", "dchub://dup:411", "dchub://two:411", "dchub://fo-b:411"]
    delays = {address: 0.005 * (index + 1) for index, address in enumerate(addresses)}
    reference = _render(build(make_sources([0, 1]), pinger=FakePinger(delays=delays)))
    for order in ([0, 1], [1, 0]):
        result = build(make_sources(order), pinger=FakePinger(delays=delays))
        assert _render(result) == reference


def _render(hubs: Sequence[Hub]) -> bytes:
    return render_hublist(hubs, "2026-12-18 12:00:00")


# --- golden corpus -----------------------------------------------------------


def test_golden_corpus() -> None:
    corpus = Path(__file__).parent / "fixtures" / "corpus"
    sources = [
        LocalFileSource(corpus / "own.xml", Source.OWN, LOGGER),
        LocalFileSource(corpus / "internal.xml", Source.INTERNAL, LOGGER),
        LocalFileSource(corpus / "external_a.xml", Source.EXTERNAL, LOGGER),
        LocalFileSource(corpus / "external_b.xml", Source.EXTERNAL, LOGGER),
    ]
    result = build_hublist(sources, pinger=None, max_ping_workers=1, ping_timeout=1, logger=LOGGER)
    expected = (Path(__file__).parent / "fixtures" / "golden_hublist.xml").read_bytes()
    assert render_hublist(result.hubs, "2026-12-18 12:00:00") == expected


# --- CLI ---------------------------------------------------------------------


def test_parse_args_defaults() -> None:
    args = cli.parse_args([])
    assert args.output == "hublist.xml"
    assert args.timeout == 10
    assert args.max_ping_workers == 5
    assert args.ping_timeout == 15
    assert args.no_ping is False
    assert args.skip_unchanged is False
    assert args.own_file is None
    assert args.internal_file is None


def test_parse_args_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.parse_args(["--version"])
    assert error.value.code == 0
    assert "2.0.0" in capsys.readouterr().out


def test_run_writes_outputs_and_skip_unchanged(tmp_path: Path) -> None:
    source = FakeSource("own", Source.OWN, xml_doc(online_hub("dchub://own:411", "Own")))
    output = tmp_path / "out" / "hublist.xml"
    args = cli.parse_args(["--no-ping", "--output", str(output), "--skip-unchanged"])
    first = cli.run(
        args,
        [source],
        None,
        logger=LOGGER,
        clock=lambda: datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC),
    )
    assert first == 0
    xml_bytes = output.read_bytes()
    assert b'Generated="2026-12-18 12:00:00"' in xml_bytes
    assert bz2.decompress((tmp_path / "out" / "hublist.xml.bz2").read_bytes()) == xml_bytes

    second = cli.run(
        args,
        [source],
        None,
        logger=LOGGER,
        clock=lambda: datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC),
    )
    assert second == 0
    assert output.read_bytes() == xml_bytes


def test_run_without_usable_source_returns_one(tmp_path: Path) -> None:
    args = cli.parse_args(["--no-ping", "--output", str(tmp_path / "out.xml")])
    assert cli.run(args, [FakeSource("bad", Source.EXTERNAL, None)], None, logger=LOGGER) == 1


def test_main_with_local_files_and_internal_equal_to_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "EXTERNAL_HUBLISTS", ())
    monkeypatch.setattr(cli, "LOCAL_HUBLISTS", ())
    own = tmp_path / "ownDataHublist.xml"
    own.write_bytes(xml_doc(online_hub("dchub://own:411", "Own")))
    output = tmp_path / "hublist.xml"
    output.write_bytes(render_hublist([], "2026-01-01 00:00:00"))
    internal = tmp_path / "hublist.xml.bz2"
    internal.write_bytes(
        bz2.compress(
            xml_doc(
                online_hub("dchub://previous:411", "Previous"),
                {
                    "Address": "dchub://gone:411",
                    "Name": "Gone",
                    "Encoding": "UTF-8",
                    "Status": "Offline",
                },
            )
        )
    )
    status = cli.main(
        [
            "--no-ping",
            "--own-file",
            str(own),
            "--internal-file",
            str(internal),
            "--output",
            str(output),
        ]
    )
    assert status == 0
    addresses = [
        element.get("Address") for element in ET.fromstring(output.read_bytes()).iter("Hub")
    ]
    assert "dchub://own:411" in addresses
    assert "dchub://previous:411" in addresses


def test_main_rejects_missing_ping_tool(tmp_path: Path) -> None:
    args = ["--ping-tool", str(tmp_path / "missing-dcping"), "--output", str(tmp_path / "o.xml")]
    assert cli.main(args) == 1


def test_script_entry_point_prints_version() -> None:
    completed = subprocess.run(
        [sys.executable, "hublist.py", "--version"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0
    assert "2.0.0" in completed.stdout


def test_apply_ping_outcome_is_pure_for_error_codes() -> None:
    hub = hub_from_attributes(
        {"Address": "dchub://h:411", "Encoding": "UTF-8", "Status": "Online"},
        source=Source.EXTERNAL,
    )
    outcome = PingOutcome({"Address": "dchub://h:411", "Status": "Error", "ErrCode": "226"}, 1)
    assert apply_ping_outcome(hub, outcome, logger=LOGGER) is None
