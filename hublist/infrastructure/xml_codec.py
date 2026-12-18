"""XML hub list reading/writing, bz2 compression and atomic output."""

from __future__ import annotations

import bz2
import os
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path

from ..config import BZ2_COMPRESS_LEVEL, HUBLIST_ADDRESS, HUBLIST_NAME
from ..domain.hub import COLUMNS, Hub, hub_attributes


class XmlDecodeError(ValueError):
    """Raised when a payload is not a readable hublist XML document."""


def read_hubs(payload: bytes) -> list[dict[str, str]]:
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise XmlDecodeError(str(error)) from error
    return [dict(element.attrib) for element in root.iter("Hub")]


def render_hublist(hubs: Sequence[Hub], generated: str) -> bytes:
    root = ET.Element(
        "Hublist",
        {"Name": HUBLIST_NAME, "Address": HUBLIST_ADDRESS, "Generated": generated},
    )
    hubs_element = ET.SubElement(root, "Hubs")
    columns_element = ET.SubElement(hubs_element, "Columns")
    for column in COLUMNS:
        ET.SubElement(columns_element, "Column", {"Name": column.name, "Type": column.type})
    for hub in hubs:
        ET.SubElement(hubs_element, "Hub", hub_attributes(hub))
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def compress_bz2(xml_bytes: bytes) -> bytes:
    return bz2.compress(xml_bytes, compresslevel=BZ2_COMPRESS_LEVEL)


def _read_existing(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _payload_signature(xml_bytes: bytes) -> bytes | None:
    """Canonical serialization of a hublist without its Generated timestamp."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    root.attrib.pop("Generated", None)
    return ET.tostring(root, encoding="UTF-8")


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        Path(temp_name).chmod(0o644)
        Path(temp_name).replace(path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def write_outputs(
    xml_path: Path,
    hubs: Sequence[Hub],
    generated: str,
    *,
    skip_unchanged: bool = False,
) -> bool:
    """Write the XML file and its bz2 sibling.

    Returns ``True`` when the XML file was rewritten, ``False`` when the hub
    payload was unchanged and ``skip_unchanged`` was set.
    """
    new_xml = render_hublist(hubs, generated)
    existing_xml = _read_existing(xml_path)
    unchanged = (
        skip_unchanged
        and existing_xml is not None
        and _payload_signature(existing_xml) == _payload_signature(new_xml)
    )
    if unchanged and existing_xml is not None:
        final_xml = existing_xml
        rewritten = False
    else:
        _atomic_write(xml_path, new_xml)
        final_xml = new_xml
        rewritten = True
    bz2_path = xml_path.with_name(xml_path.name + ".bz2")
    expected_bz2 = compress_bz2(final_xml)
    if _read_existing(bz2_path) != expected_bz2:
        _atomic_write(bz2_path, expected_bz2)
    return rewritten
