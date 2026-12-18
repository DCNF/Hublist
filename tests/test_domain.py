"""Unit tests for the pure domain layer."""

from __future__ import annotations

import itertools
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from hublist.domain import address as addr
from hublist.domain.dedup import (
    collect_known_identity_keys,
    collect_offline_identity_keys,
    drop_offline_hubs,
    group_duplicates,
    hub_identity_keys,
    merge_group,
)
from hublist.domain.hub import (
    COLUMNS,
    STATUS_OFFLINE,
    STATUS_ONLINE,
    SUPPORTED_ENCODINGS,
    Hub,
    Source,
    apply_protocol_rules,
    hub_attributes,
    hub_from_attributes,
    is_encoding_supported,
    normalize_encoding,
    normalize_hub,
    normalize_numeric,
    normalize_status,
)

FIXTURES = Path(__file__).parent / "fixtures"


def make_hub(
    address: str,
    *,
    source: Source = Source.EXTERNAL,
    name: str = "",
    description: str = "",
    users: str = "",
    country: str = "",
    shared: str = "",
    encoding: str = "",
    email: str = "",
    asn: str = "",
    status: str = "",
    failover: tuple[str, ...] = (),
) -> Hub:
    return Hub(
        address=address,
        source=source,
        name=name,
        description=description,
        users=users,
        country=country,
        shared=shared,
        encoding=encoding,
        email=email,
        asn=asn,
        status=status,
        failover=failover,
    )


def prepared(attrs: dict[str, str], source: Source) -> Hub | None:
    hub = normalize_hub(hub_from_attributes(attrs, source=source))
    return apply_protocol_rules(hub) if hub is not None else None


# --- address -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("dchub://Example.COM", "dchub://example.com:411"),
        ("dchub://example.com:5000", "dchub://example.com:5000"),
        ("example.com:411", "dchub://example.com:411"),
        ("example.com", "dchub://example.com:411"),
        ("nmdc://example.com", "nmdc://example.com:411"),
        ("adcs://example.com", "adcs://example.com:411"),
        (
            "adcs://example.com:9111/?kp=SHA256/AbCdEf",
            "adcs://example.com:9111/?kp=SHA256/AbCdEf",
        ),
        ("adcs://example.com:9111?kp=SHA256/AbCdEf", "adcs://example.com:9111/?kp=SHA256/AbCdEf"),
        ("dchub://example.com:411/", "dchub://example.com:411"),
        ("adc://[2001:db8::1]:411", "adc://[2001:db8::1]:411"),
    ],
)
def test_normalize_address(raw: str, expected: str) -> None:
    assert addr.normalize_address(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "dchub://",
        "dchub://example.com:abc",
        "dchub://example.com:0",
        "dchub://example.com:70000",
        "http://example.com:80",
        "adc://quadrinhos.dedyn.io:6000 (Ipv4)",
        "adc://bad host:411",
    ],
)
def test_normalize_address_rejects_invalid(raw: str) -> None:
    assert addr.normalize_address(raw) is None


def test_address_key_ignores_query_and_host_case() -> None:
    key = addr.address_key("adcs://Example.com:411/?kp=SHA256/AbC")
    assert key == ("adcs", "example.com", 411)
    assert key == addr.address_key("adcs://example.com:411?kp=SHA256/XyZ")


@pytest.mark.parametrize(
    ("address", "priority"),
    [
        ("adcs://h:411?kp=SHA256/AbC", 1),
        ("adcs://h:411", 2),
        ("adc://h:411", 3),
        ("nmdcs://h:411", 4),
        ("dchubs://h:411", 4),
        ("dchub://h:411", 5),
        ("nmdc://h:411", 5),
        ("http://h:80", 6),
    ],
)
def test_protocol_priority(address: str, priority: int) -> None:
    assert addr.protocol_priority(address) == priority


def test_protocol_predicates() -> None:
    assert addr.is_dc_scheme("dchub") and addr.is_dc_scheme("NMDCS")
    assert addr.is_adc_scheme("adcs") and not addr.is_adc_scheme("dchub")
    assert addr.is_secure_scheme("nmdcs") and not addr.is_secure_scheme("dchub")
    assert addr.scheme_of("ADCS://h:411") == "adcs"
    assert addr.scheme_of("no-scheme") == ""


# --- hub ---------------------------------------------------------------------


def test_hub_from_attributes_maps_and_strips() -> None:
    hub = hub_from_attributes(
        {
            "Address": " dchub://h:411 ",
            "Name": "Hub",
            "Users": "12",
            "Encoding": "CP1252",
            "Failover": "dchub://h2:411",
            "ErrCode": "226",
            "_source": "internal",
        },
        source=Source.OWN,
    )
    assert hub.address == "dchub://h:411"
    assert hub.name == "Hub"
    assert hub.users == "12"
    assert hub.failover == ("dchub://h2:411",)
    assert hub.source is Source.OWN
    assert not hasattr(hub, "err_code")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0.000000", "0"),
        ("8465395216460.000000", "8465395216460"),
        ("1048576", "1048576"),
        (" 42 ", "42"),
        ("", ""),
        ("abc", "abc"),
        ("1.5", "1.5"),
        ("NaN", "NaN"),
    ],
)
def test_normalize_numeric(value: str, expected: str) -> None:
    assert normalize_numeric(value) == expected


def test_normalize_status() -> None:
    assert normalize_status(" online ") == STATUS_ONLINE
    assert normalize_status("OFFLINE") == STATUS_OFFLINE
    assert normalize_status("Error") == "Error"
    assert normalize_status("weird") == "weird"
    assert normalize_status("") == ""


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("UTF-8", "UTF-8"),
        ("utf8", "UTF-8"),
        ("cp 1250", "CP1250"),
        ("CP 1251", "CP1251"),
        ("windows-1252", "CP1252"),
        ("windows 1257", "CP1257"),
        ("gb18030", "GB18030"),
        ("", ""),
        ("UTF8MB4", "UTF8MB4"),
    ],
)
def test_normalize_encoding(value: str, expected: str) -> None:
    assert normalize_encoding(value) == expected
    assert is_encoding_supported(value) == (expected.lower() in SUPPORTED_ENCODINGS)


def test_normalize_hub_normalizes_fields_and_failovers() -> None:
    hub = hub_from_attributes(
        {
            "Address": "DCHUB://Example.com",
            "Shared": "8465395216460.000000",
            "Status": "online",
            "Failover": "dchub://example.com:411/",
        },
        source=Source.EXTERNAL,
    )
    normalized = normalize_hub(hub)
    assert normalized is not None
    assert normalized.address == "dchub://example.com:411"
    assert normalized.shared == "8465395216460"
    assert normalized.status == STATUS_ONLINE
    # Self-referencing failover is dropped.
    assert normalized.failover == ()


def test_normalize_hub_keeps_distinct_failover_and_drops_invalid() -> None:
    hub = hub_from_attributes(
        {"Address": "dchub://a:411", "Failover": "dchub://b:411"},
        source=Source.EXTERNAL,
    )
    normalized = normalize_hub(hub)
    assert normalized is not None
    assert normalized.failover == ("dchub://b:411",)

    invalid = hub_from_attributes(
        {"Address": "dchub://a:411", "Failover": "dchub://bad:abc"},
        source=Source.EXTERNAL,
    )
    normalized_invalid = normalize_hub(invalid)
    assert normalized_invalid is not None
    assert normalized_invalid.failover == ()


def test_normalize_hub_returns_none_for_invalid_address() -> None:
    hub = hub_from_attributes({"Address": "dchub://h:abc"}, source=Source.EXTERNAL)
    assert normalize_hub(hub) is None


def test_apply_protocol_rules_encoding() -> None:
    dc_ok = make_hub("dchub://h:411", encoding="CP1251")
    assert apply_protocol_rules(dc_ok) == dc_ok

    dc_spaced = make_hub("dchub://h:411", encoding="CP 1250")
    normalized = normalize_hub(dc_spaced)
    assert normalized is not None
    assert normalized.encoding == "CP1250"
    assert apply_protocol_rules(normalized) is not None

    dc_bad = make_hub("dchub://h:411", encoding="UTF-16")
    assert apply_protocol_rules(dc_bad) is None

    dc_empty = make_hub("dchub://h:411")
    assert apply_protocol_rules(dc_empty) is None

    adc = make_hub("adcs://h:411", encoding="CP1252")
    ruled = apply_protocol_rules(adc)
    assert ruled is not None
    assert ruled.encoding == "UTF-8"


def test_hub_attributes_contract() -> None:
    hub = make_hub(
        "dchub://h:411",
        name="Name",
        users="5",
        encoding="UTF-8",
        failover=("dchub://z:411", "dchub://a:411"),
        source=Source.INTERNAL,
    )
    attributes = hub_attributes(hub)
    assert list(attributes) == ["Address", "Name", "Users", "Encoding", "Failover"]
    assert attributes["Failover"] == "dchub://a:411"
    assert "Description" not in attributes
    assert len(COLUMNS) == 22
    assert [column.name for column in COLUMNS][:2] == ["Address", "Name"]
    assert COLUMNS[-1].name == "Failover"


# --- dedup / merge -----------------------------------------------------------


def test_group_duplicates_by_address_failover_and_nmdc_identity() -> None:
    by_address = [
        make_hub("dchub://a:411", name="A", users="1"),
        make_hub("dchub://a:411", name="A", users="2"),
    ]
    assert len(group_duplicates(by_address)) == 1

    by_failover = [
        make_hub("dchub://a:411", failover=("dchub://b:411",)),
        make_hub("dchub://b:411"),
    ]
    assert len(group_duplicates(by_failover)) == 1

    by_failover_pair = [
        make_hub("dchub://a:411", failover=("dchub://shared:411",)),
        make_hub("dchub://b:411", failover=("dchub://shared:411",)),
    ]
    assert len(group_duplicates(by_failover_pair)) == 1

    nmdc = [
        make_hub("dchub://a:411", name="N", description="D", encoding="CP1252"),
        make_hub("dchub://b:411", name="N", description="D", encoding="CP1252"),
    ]
    assert len(group_duplicates(nmdc)) == 1

    adc_not_nmdc = [
        make_hub("adc://a:411", name="N", description="D", encoding="UTF-8"),
        make_hub("adc://b:411", name="N", description="D", encoding="UTF-8"),
    ]
    assert len(group_duplicates(adc_not_nmdc)) == 2

    incomplete_nmdc = [
        make_hub("dchub://a:411", name="N", encoding="CP1252"),
        make_hub("dchub://b:411", name="N", encoding="CP1252"),
    ]
    assert len(group_duplicates(incomplete_nmdc)) == 2


def test_group_duplicates_is_transitive() -> None:
    hubs = [
        make_hub("dchub://a:411", failover=("dchub://b:411",)),
        make_hub("dchub://b:411", name="N", description="D", encoding="CP1252"),
        make_hub("dchub://c:411", name="N", description="D", encoding="CP1252"),
        make_hub("dchub://unrelated:411"),
    ]
    merged = group_duplicates(hubs)
    assert len(merged) == 2
    assert {hub.address for hub in merged} == {"dchub://a:411", "dchub://unrelated:411"}


def test_merge_precedence_source_and_data_ranks() -> None:
    internal = make_hub(
        "dchub://i:411",
        name="Internal",
        description="",
        users="10",
        encoding="CP1252",
        source=Source.INTERNAL,
        failover=("dchub://i:411",),
    )
    external = make_hub(
        "dchub://i:411",
        name="External",
        description="from external",
        users="20",
        encoding="CP1252",
        source=Source.EXTERNAL,
    )
    own = make_hub(
        "dchub://i:411",
        name="Own",
        users="30",
        encoding="CP1252",
        source=Source.OWN,
    )
    merged = merge_group([own, external, internal])
    # Best source tag wins: own > external > internal.
    assert merged.source is Source.OWN
    # Internal data is the most trusted when present...
    assert merged.name == "Internal"
    assert merged.users == "10"
    # ...and missing internal values fall back to the next best member.
    assert merged.description == "from external"


def test_merge_is_order_independent() -> None:
    members = [
        make_hub(
            "dchub://i:411",
            name="Internal",
            email="internal@x",
            source=Source.INTERNAL,
            encoding="CP1252",
        ),
        make_hub(
            "dchub://i:411",
            name="External",
            description="ext",
            source=Source.EXTERNAL,
            encoding="CP1252",
        ),
        make_hub(
            "dchub://i:411", name="Own", description="own", source=Source.OWN, encoding="CP1252"
        ),
    ]
    results = {merge_group(list(permutation)) for permutation in itertools.permutations(members)}
    assert len(results) == 1

    hubs = [make_hub("dchub://a:411"), make_hub("dchub://b:411", failover=("dchub://a:411",))]
    first = group_duplicates(hubs)
    reversed_order = group_duplicates(list(reversed(hubs)))
    assert first == reversed_order


def test_merge_excludes_failover_pointing_to_own_addresses() -> None:
    members = [
        make_hub("dchub://a:411", failover=("dchub://b:411", "dchub://c:411")),
        make_hub("dchub://b:411", failover=("dchub://a:411",)),
    ]
    merged = merge_group(members)
    assert merged.failover == ("dchub://c:411",)


def test_merge_prefers_kp_address_string() -> None:
    plain = make_hub("adcs://h:411", name="N", encoding="UTF-8")
    with_kp = make_hub("adcs://h:411/?kp=SHA256/AbC", name="N", encoding="UTF-8")
    for order in ([plain, with_kp], [with_kp, plain]):
        merged = merge_group(order)
        assert merged.address == "adcs://h:411/?kp=SHA256/AbC"


def test_merge_prefers_hostname_over_ip_literal() -> None:
    hostname = make_hub("dchub://hub.example:411", source=Source.EXTERNAL, encoding="CP1252")
    ip = make_hub("dchub://10.0.0.1:411", source=Source.EXTERNAL, encoding="CP1252")
    for order in ([hostname, ip], [ip, hostname]):
        assert merge_group(order).address == "dchub://hub.example:411"


def test_merge_value_rank_beats_address_tie_break() -> None:
    first = make_hub("dchub://a.example:411", source=Source.EXTERNAL, country="Poland")
    second = make_hub("dchub://z.example:411", source=Source.EXTERNAL, country="United Kingdom")
    for order in ([first, second], [second, first]):
        assert merge_group(order).country == "United Kingdom"


def test_merge_tie_break_prefers_informative_values() -> None:
    placeholder = make_hub("dchub://h:411", source=Source.EXTERNAL, asn="0", encoding="CP1252")
    informative = make_hub(
        "dchub://h:411", source=Source.EXTERNAL, asn="OVH SAS", encoding="CP1252"
    )
    for order in ([placeholder, informative], [informative, placeholder]):
        merged = merge_group(order)
        assert merged.asn == "OVH SAS"

    short = make_hub("dchub://h:411", source=Source.EXTERNAL, country="Poland")
    long = make_hub("dchub://h:411", source=Source.EXTERNAL, country="Ukraine")
    for order in ([short, long], [long, short]):
        assert merge_group(order).country == "Ukraine"


def test_merge_prefers_address_from_most_trusted_source() -> None:
    internal = make_hub("dchub://shared:411", source=Source.INTERNAL, encoding="CP1252")
    external = make_hub(
        "dchub://backup:411", source=Source.EXTERNAL, failover=("dchub://shared:411",)
    )
    merged = merge_group([external, internal])
    assert merged.address == "dchub://shared:411"


def test_group_duplicates_sorts_deterministically() -> None:
    hubs = [
        make_hub("dchub://z:411", encoding="UTF-8"),
        make_hub("adc://b:411", encoding="UTF-8"),
        make_hub("adcs://c:411", encoding="UTF-8"),
        make_hub("adcs://a:411?kp=SHA256/AbC", encoding="UTF-8"),
    ]
    merged = group_duplicates(hubs)
    assert [hub.address for hub in merged] == [
        "adcs://a:411?kp=SHA256/AbC",
        "adcs://c:411",
        "adc://b:411",
        "dchub://z:411",
    ]


# --- retention ---------------------------------------------------------------


def test_offline_retention_truth_table() -> None:
    offline = make_hub("dchub://off:411", status=STATUS_OFFLINE, source=Source.INTERNAL)
    offline_failover = make_hub(
        "dchub://off2:411",
        status=STATUS_OFFLINE,
        failover=("dchub://fo:411",),
        source=Source.INTERNAL,
    )
    online = make_hub("dchub://on:411", status=STATUS_ONLINE, source=Source.INTERNAL)
    offline_keys = collect_offline_identity_keys([offline, offline_failover, online])
    assert ("dchub", "off", 411) in offline_keys
    assert ("dchub", "fo", 411) in offline_keys
    assert ("dchub", "on", 411) not in offline_keys

    prev_offline = {("dchub", "off", 411), ("dchub", "fo", 411)}
    kept_address = drop_offline_hubs(
        [offline], prev_offline_keys=prev_offline, known_keys={("dchub", "off", 411)}
    )
    assert kept_address == [offline]

    known_via_failover = make_hub(
        "dchub://known:411",
        status=STATUS_ONLINE,
        failover=("dchub://fo:411",),
        source=Source.EXTERNAL,
    )
    known_keys = collect_known_identity_keys([known_via_failover])
    kept = drop_offline_hubs(
        [offline_failover], prev_offline_keys=prev_offline, known_keys=known_keys
    )
    assert kept == [offline_failover]

    internal_only = make_hub("dchub://int:411", source=Source.INTERNAL)
    assert collect_known_identity_keys([internal_only]) == set()

    dropped = drop_offline_hubs([offline], prev_offline_keys=prev_offline, known_keys=set())
    assert dropped == []

    first_time = drop_offline_hubs([offline], prev_offline_keys=set(), known_keys=set())
    assert first_time == [offline]

    assert drop_offline_hubs([online], prev_offline_keys=prev_offline, known_keys=set()) == [online]


def test_hub_identity_keys_include_failovers() -> None:
    hub = make_hub("dchub://a:411", failover=("dchub://b:411",))
    assert hub_identity_keys(hub) == {("dchub", "a", 411), ("dchub", "b", 411)}


# --- regression: published duplicates ----------------------------------------


def test_published_duplicates_collapse() -> None:
    root = ET.parse(FIXTURES / "published_duplicates.xml").getroot()
    hubs = []
    for element in root.iter("Hub"):
        hub = normalize_hub(hub_from_attributes(dict(element.attrib), source=Source.EXTERNAL))
        assert hub is not None
        hubs.append(hub)
    merged = group_duplicates(hubs)
    assert len(merged) == 2
    assert {hub.address for hub in merged} == {
        "dchub://doctorjulia.pwiam.com:2020",
        "dchub://piter.feardc.net:411",
    }
    for hub in merged:
        assert hub.failover == () or all(
            addr.address_key(failover) != addr.address_key(hub.address) for failover in hub.failover
        )
