from pathlib import Path

import pytest

from hl7_fhir_bridge.hl7.parser import parse
from hl7_fhir_bridge.hl7.validate import AckCode, ErrorCode, Severity, validate

SAMPLES = Path(__file__).parent.parent / "samples"


def load(name: str):
    return parse((SAMPLES / f"{name}.hl7").read_bytes().decode())


@pytest.mark.parametrize(
    "sample, ack_code, problems",
    [
        ("adt_a01_admit", AckCode.ACCEPT, []),
        ("adt_a08_update", AckCode.ACCEPT, []),
        ("adt_a03_discharge", AckCode.ACCEPT, []),
        ("adt_a01_messy", AckCode.ACCEPT, [("PID-8", ErrorCode.TABLE_VALUE_NOT_FOUND)]),
        ("bad_missing_patient_id", AckCode.ERROR, [("PID-3", ErrorCode.REQUIRED_FIELD_MISSING)]),
        ("bad_invalid_birth_date", AckCode.ERROR, [("PID-7", ErrorCode.DATA_TYPE_ERROR)]),
        (
            "bad_discharge_without_date",
            AckCode.ERROR,
            [("PV1-45", ErrorCode.REQUIRED_FIELD_MISSING)],
        ),
        ("bad_unsupported_order", AckCode.REJECT, [("MSH-9", ErrorCode.UNSUPPORTED_MESSAGE_TYPE)]),
    ],
)
def test_samples(sample, ack_code, problems):
    result = validate(load(sample))
    assert result.ack_code is ack_code
    assert [(i.location, i.code) for i in result.issues] == problems


def test_unknown_sex_is_only_a_warning():
    result = validate(load("adt_a01_messy"))
    assert result.accepted
    assert result.issues[0].severity is Severity.WARNING


def build(*segments: str):
    return parse("\r".join(segments))


MSH_A01 = r"MSH|^~\&|S|F|R|F|20261207||ADT^A01|C1|P|2.5.1"
PID = "PID|1||MRN1^^^H^MR||LAST^FIRST||19800415|F"
PV1 = "PV1|1|I" + "|" * 17 + "V1"


def test_minimal_admit_is_accepted():
    assert validate(build(MSH_A01, PID, PV1)).accepted


def test_unsupported_event_and_version_are_rejected_together():
    msh = r"MSH|^~\&|S|F|R|F|20261207||ADT^A04|C1|P|2.2"
    result = validate(build(msh, PID, PV1))
    assert result.ack_code is AckCode.REJECT
    assert [i.code for i in result.issues] == [
        ErrorCode.UNSUPPORTED_EVENT,
        ErrorCode.UNSUPPORTED_VERSION,
    ]


def test_missing_control_id_is_rejected():
    msh = r"MSH|^~\&|S|F|R|F|20261207||ADT^A01||P|2.5.1"
    assert validate(build(msh, PID, PV1)).ack_code is AckCode.REJECT


def test_missing_segments():
    result = validate(build(MSH_A01, PV1))
    assert [(i.location, i.code) for i in result.issues] == [("PID", ErrorCode.SEGMENT_SEQUENCE)]
    result = validate(build(MSH_A01, PID))
    assert [(i.location, i.code) for i in result.issues] == [("PV1", ErrorCode.SEGMENT_SEQUENCE)]


def test_patient_id_counts_if_any_repetition_has_one():
    pid = "PID|1||^^^H^AN~MRN1^^^H^MR||LAST^FIRST"
    assert validate(build(MSH_A01, pid, PV1)).accepted


def test_explicit_null_family_name_is_an_error():
    pid = 'PID|1||MRN1||""'
    result = validate(build(MSH_A01, pid, PV1))
    assert [(i.location, i.code) for i in result.issues] == [
        ("PID-5", ErrorCode.REQUIRED_FIELD_MISSING)
    ]


def test_visit_number_and_patient_class_are_required():
    result = validate(build(MSH_A01, PID, "PV1|1"))
    assert [i.location for i in result.issues] == ["PV1-2", "PV1-19"]
    result = validate(build(MSH_A01, PID, "PV1|1|Q" + "|" * 17 + "V1"))
    assert [(i.location, i.code) for i in result.issues] == [
        ("PV1-2", ErrorCode.TABLE_VALUE_NOT_FOUND)
    ]
