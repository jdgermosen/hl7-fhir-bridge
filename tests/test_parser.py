import pytest

from hl7_fhir_bridge.hl7.parser import (
    HL7_NULL,
    Delimiters,
    HL7ParseError,
    escape,
    parse,
    unescape,
)

ADMIT = "\r".join(
    [
        r"MSH|^~\&|ADT_SENDER|GENHOSP|BRIDGE|BRIDGE|20261207083000-0500||ADT^A01^ADT_A01|MSG1|P|2.5.1",
        "PID|1||MRN100001^^^GENHOSP^MR~900111^^^GENHOSP^PI||TESTPATIENT^ALEX^J||19800415|F",
        "PV1|1|I",
    ]
)


def test_msh_fields_are_numbered_like_the_standard():
    msg = parse(ADMIT)
    assert msg.get("MSH-1") == "|"
    assert msg.get("MSH-2") == r"^~\&"
    assert msg.get("MSH-3") == "ADT_SENDER"
    assert msg.get("MSH-9.1") == "ADT"
    assert msg.event == "A01"
    assert msg.control_id == "MSG1"
    assert msg.get("MSH-12") == "2.5.1"


def test_components_and_repetitions():
    msg = parse(ADMIT)
    assert msg.get("PID-5.1") == "TESTPATIENT"
    assert msg.get("PID-5.2") == "ALEX"
    assert msg.get("PID-3") == "MRN100001"
    assert msg.get("PID-3[2]") == "900111"
    assert msg.get("PID-3[2].5") == "PI"
    assert len(msg.first("PID").repetitions(3)) == 2


def test_missing_values_are_empty_strings():
    msg = parse(ADMIT)
    assert msg.get("PID-5.4") == ""
    assert msg.get("PID-30") == ""
    assert msg.get("PID-3[5]") == ""
    assert msg.get("ZZZ-1") == ""


def test_explicit_null_is_kept_apart_from_empty():
    msg = parse(ADMIT + '\rPD1|||""')
    assert msg.get("PD1-3") == HL7_NULL
    assert msg.get("PD1-2") == ""


@pytest.mark.parametrize("separator", ["\r", "\n", "\r\n"])
def test_accepts_any_line_ending(separator):
    msg = parse(ADMIT.replace("\r", separator))
    assert [s.name for s in msg.segments] == ["MSH", "PID", "PV1"]


def test_reads_custom_delimiters_from_msh():
    text = "MSH#*!@%#A#B#C#D#20261207##ADT*A08#MSG2#P#2.5\rPID#1##ID1!ID2##LAST*FIRST"
    msg = parse(text)
    assert msg.delimiters == Delimiters("#", "*", "!", "@", "%")
    assert msg.event == "A08"
    assert msg.get("PID-3[2]") == "ID2"
    assert msg.get("PID-5.2") == "FIRST"


def test_escaped_delimiters_survive_the_split():
    msg = parse(ADMIT + r"|||12 OAK ST \T\ ELM ST\S\REAR^^SPRINGFIELD")
    assert msg.get("PV1-5") == "12 OAK ST & ELM ST^REAR"
    assert msg.get("PV1-5.3") == "SPRINGFIELD"


def test_raw_field_keeps_the_original_text():
    msg = parse(ADMIT)
    assert msg.raw_field("MSH", 9) == "ADT^A01^ADT_A01"
    assert msg.raw_field("MSH", 1) == "|"
    assert msg.raw_field("PID", 3) == "MRN100001^^^GENHOSP^MR~900111^^^GENHOSP^PI"


@pytest.mark.parametrize(
    "escaped, plain",
    [
        (r"A\F\B", "A|B"),
        (r"A\S\B\T\C\R\D", "A^B&C~D"),
        (r"C:\E\temp", "C:\\temp"),
        (r"line1\.br\line2", "line1\nline2"),
        ("\\X41\\", "A"),
        ("\\H\\bold\\N\\", "\\H\\bold\\N\\"),
        ("no closing \\F", "no closing \\F"),
    ],
)
def test_unescape(escaped, plain):
    assert unescape(escaped) == plain


def test_escape_round_trips():
    text = r"A|B^C&D~E\F"
    assert escape(text) == r"A\F\B\S\C\T\D\R\E\E\F"
    assert unescape(escape(text)) == text


@pytest.mark.parametrize(
    "text",
    [
        "",
        "PID|1||X",
        "MSH|^~",
        "MSH|^^\\&|A",
        r"MSH|^~\&|A|B|C|D|20261207||ADT^A01|1|P|2.5.1" + "\rpid|1",
    ],
)
def test_rejects_structurally_invalid_text(text):
    with pytest.raises(HL7ParseError):
        parse(text)
