"""Tests for the XML codec and atomic output writing."""

from __future__ import annotations

import bz2
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from hublist.domain.hub import COLUMNS, Hub, Source, hub_attributes, hub_from_attributes
from hublist.infrastructure.xml_codec import (
    XmlDecodeError,
    compress_bz2,
    read_hubs,
    render_hublist,
    write_outputs,
)

SAMPLE = b"""<?xml version='1.0' encoding='UTF-8'?>
<Hubs>
  <Hub Address="dchub://a:411" Name="A" Users="2" />
  <Hub Address="dchub://b:411" Name="B" />
</Hubs>"""


def sample_hub(address: str = "dchub://a:411") -> Hub:
    return hub_from_attributes(
        {
            "Address": address,
            "Name": "Hub",
            "Description": "Desc",
            "Users": "12",
            "Country": "Poland",
            "Shared": "1024",
            "Encoding": "CP1252",
            "Status": "Online",
            "Failover": "dchub://backup:411",
        },
        source=Source.EXTERNAL,
    )


def test_read_hubs_parses_attributes() -> None:
    hubs = read_hubs(SAMPLE)
    assert hubs == [
        {"Address": "dchub://a:411", "Name": "A", "Users": "2"},
        {"Address": "dchub://b:411", "Name": "B"},
    ]


def test_read_hubs_raises_on_invalid_xml() -> None:
    with pytest.raises(XmlDecodeError):
        read_hubs(b"<Hubs><Hub")


def test_render_hublist_contract() -> None:
    payload = render_hublist([sample_hub()], "2026-12-18 12:00:00")
    assert payload.startswith(b"<?xml version='1.0' encoding='UTF-8'?>")
    root = ET.fromstring(payload)
    assert root.tag == "Hublist"
    assert root.attrib == {
        "Name": "The DCNF Hublist",
        "Address": "https://dcnf.github.io/Hublist/",
        "Generated": "2026-12-18 12:00:00",
    }
    columns = root.findall("./Hubs/Columns/Column")
    assert [(column.get("Name"), column.get("Type")) for column in columns] == [
        (column.name, column.type) for column in COLUMNS
    ]
    assert len(columns) == 22
    hubs = root.findall("./Hubs/Hub")
    assert len(hubs) == 1
    attributes = hubs[0].attrib
    assert attributes["Address"] == "dchub://a:411"
    assert "Minslots" not in attributes  # empty attributes are omitted


def test_render_hublist_is_deterministic() -> None:
    hubs = [sample_hub("dchub://z:411"), sample_hub("dchub://a:411")]
    first = render_hublist(hubs, "2026-12-18 12:00:00")
    second = render_hublist(hubs, "2026-12-18 12:00:00")
    assert first == second
    assert render_hublist(hubs, "2026-12-18 12:00:01") != first


def test_render_read_roundtrip() -> None:
    hub = sample_hub()
    payload = render_hublist([hub], "2026-12-18 12:00:00")
    attributes = read_hubs(payload)[0]
    rebuilt = hub_from_attributes(attributes, source=hub.source)
    assert hub_attributes(rebuilt) == hub_attributes(hub)


def test_compress_bz2_is_deterministic() -> None:
    payload = render_hublist([sample_hub()], "2026-12-18 12:00:00")
    first = compress_bz2(payload)
    assert first == compress_bz2(payload)
    assert bz2.decompress(first) == payload


def test_write_outputs_creates_xml_and_bz2(tmp_path: Path) -> None:
    xml_path = tmp_path / "nested" / "hublist.xml"
    rewritten = write_outputs(xml_path, [sample_hub()], "2026-12-18 12:00:00")
    assert rewritten is True
    xml_bytes = xml_path.read_bytes()
    assert b'Generated="2026-12-18 12:00:00"' in xml_bytes
    bz2_path = tmp_path / "nested" / "hublist.xml.bz2"
    assert bz2.decompress(bz2_path.read_bytes()) == xml_bytes
    assert [path.name for path in xml_path.parent.iterdir() if path.name.endswith(".tmp")] == []


def test_write_outputs_skip_unchanged_keeps_previous_timestamp(tmp_path: Path) -> None:
    xml_path = tmp_path / "hublist.xml"
    write_outputs(xml_path, [sample_hub()], "2026-12-18 12:00:00")
    original_xml = xml_path.read_bytes()
    original_bz2 = (tmp_path / "hublist.xml.bz2").read_bytes()

    rewritten = write_outputs(xml_path, [sample_hub()], "2026-12-19 12:00:00", skip_unchanged=True)
    assert rewritten is False
    assert xml_path.read_bytes() == original_xml
    assert (tmp_path / "hublist.xml.bz2").read_bytes() == original_bz2

    changed = write_outputs(
        xml_path, [sample_hub("dchub://changed:411")], "2026-12-19 12:00:00", skip_unchanged=True
    )
    assert changed is True
    assert b"2026-12-19 12:00:00" in xml_path.read_bytes()


def test_write_outputs_skip_unchanged_restores_missing_or_corrupt_bz2(tmp_path: Path) -> None:
    xml_path = tmp_path / "hublist.xml"
    bz2_path = tmp_path / "hublist.xml.bz2"
    write_outputs(xml_path, [sample_hub()], "2026-12-18 12:00:00")
    expected_bz2 = bz2_path.read_bytes()

    bz2_path.unlink()
    assert (
        write_outputs(xml_path, [sample_hub()], "2026-12-19 12:00:00", skip_unchanged=True) is False
    )
    assert bz2_path.read_bytes() == expected_bz2

    bz2_path.write_bytes(b"corrupt")
    write_outputs(xml_path, [sample_hub()], "2026-12-19 12:00:00", skip_unchanged=True)
    assert bz2_path.read_bytes() == expected_bz2

    xml_path.write_bytes(b"<broken")
    rewritten = write_outputs(xml_path, [sample_hub()], "2026-12-19 12:00:00", skip_unchanged=True)
    assert rewritten is True
    assert bz2.decompress(bz2_path.read_bytes()) == xml_path.read_bytes()
