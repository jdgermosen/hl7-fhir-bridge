import pytest

from hl7_fhir_bridge.hl7.datatypes import HL7DateTime, parse_dtm


@pytest.mark.parametrize(
    "value, expected",
    [
        ("1980", HL7DateTime(1980)),
        ("198004", HL7DateTime(1980, 4)),
        ("19800415", HL7DateTime(1980, 4, 15)),
        ("202612070830", HL7DateTime(2026, 12, 7, 8, 30)),
        ("20261207083000-0500", HL7DateTime(2026, 12, 7, 8, 30, 0, offset="-0500")),
        ("20261207083000.25+0100", HL7DateTime(2026, 12, 7, 8, 30, 0, ".25", "+0100")),
        ("19800415-0500", HL7DateTime(1980, 4, 15, offset="-0500")),
    ],
)
def test_parses_every_precision(value, expected):
    assert parse_dtm(value) == expected


def test_keeps_precision_instead_of_filling_in_defaults():
    birth = parse_dtm("1980")
    assert birth.month is None and birth.day is None
    assert not birth.has_time
    assert parse_dtm("202612070830").has_time


@pytest.mark.parametrize(
    "value",
    [
        "",
        "80",
        "1980-04-15",
        "19801",
        "19801315",  # month 13
        "20260230",  # February 30
        "2026120725",  # hour 25
        "202612070830.5",  # fraction without seconds
        "20261207083000+2500",  # offset out of range
        "abc",
    ],
)
def test_rejects_malformed_values(value):
    with pytest.raises(ValueError):
        parse_dtm(value)
