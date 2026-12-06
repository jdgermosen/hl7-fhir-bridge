from datetime import UTC, datetime
from pathlib import Path

from hl7_fhir_bridge.hl7.ack import acknowledge
from hl7_fhir_bridge.hl7.parser import parse

SAMPLES = Path(__file__).parent.parent / "samples"
NOW = datetime(2026, 12, 7, 13, 30, tzinfo=UTC)


def ack_for(sample: str):
    raw = (SAMPLES / f"{sample}.hl7").read_bytes().decode()
    return acknowledge(raw, now=NOW, control_id="ACK1")


def test_accepted_message():
    ack = ack_for("adt_a01_admit")
    assert ack.text.split("\r") == [
        r"MSH|^~\&|HL7_FHIR_BRIDGE|BRIDGE|ADT_SENDER|GENHOSP|20261207133000+0000||ACK^A01^ACK|ACK1|P|2.5.1",
        "MSA|AA|MSG00001",
        "",
    ]


def test_error_lists_each_problem():
    ack = ack_for("bad_missing_patient_id")
    segments = ack.text.rstrip("\r").split("\r")
    assert segments[1] == "MSA|AE|MSG00005"
    assert segments[2] == "ERR||PID^1^3|101^patient identifier is required^HL70357|E"


def test_warning_does_not_block_acceptance():
    ack = ack_for("adt_a01_messy")
    segments = ack.text.rstrip("\r").split("\r")
    assert segments[1] == "MSA|AA|MSG00004"
    assert segments[2].startswith("ERR||PID^1^8|103^") and segments[2].endswith("|W")


def test_rejected_message():
    ack = ack_for("bad_unsupported_order")
    assert "MSA|AR|MSG00008" in ack.text
    assert "ACK^O01^ACK" in ack.text


def test_ack_is_itself_valid_hl7():
    ack = parse(ack_for("bad_invalid_birth_date").text)
    assert ack.get("MSH-9") == "ACK"
    assert ack.get("MSA-1") == "AE"
    assert ack.get("ERR-3.1") == "102"
    assert ack.get("ERR-3.2") == "birth date '19801340' is not a valid date"


def test_unparseable_text_is_rejected_with_default_header():
    ack = acknowledge("this is not HL7", now=NOW, control_id="ACK2")
    assert ack.message is None
    lines = ack.text.rstrip("\r").split("\r")
    assert lines[0] == r"MSH|^~\&|||||20261207133000+0000||ACK|ACK2|P|2.5.1"
    assert lines[1] == "MSA|AR|"
    assert lines[2].startswith("ERR|||100^a message must start with an MSH segment")


def test_ack_uses_the_senders_delimiters():
    raw = "MSH#*!@%#APP#FAC#ME#HERE#20261207##ADT*A08#C9#P#2.5\rPID#1##ID1##LAST*FIRST"
    ack = acknowledge(raw, now=NOW, control_id="ACK3")
    assert ack.text.startswith("MSH#*!@%#ME#HERE#APP#FAC#")
    assert "MSA#AE#C9" in ack.text
    # The problem text contains no delimiters here, but the location uses the sender's "*".
    assert "ERR##PV1#100*required segment PV1 is missing*HL70357#E" in ack.text


def test_text_with_delimiters_is_escaped():
    # The event code arrives escaped (\R\ is "~"). Echoed back in the ACK, it must be
    # escaped again, or the "~" would split the field into two repetitions.
    raw = r"MSH|^~\&|S|F|R|F|20261207||ADT^A9\R\9|C1|P|2.5.1"
    ack = acknowledge(raw, now=NOW, control_id="ACK4")
    assert r"ACK^A9\R\9^ACK" in ack.text
    parsed = parse(ack.text)
    assert parsed.get("MSH-9.2") == "A9~9"
    assert parsed.get("ERR-3.2").startswith("event A9~9 is not supported")
