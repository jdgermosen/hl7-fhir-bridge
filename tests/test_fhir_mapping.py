from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fhir.resources.R4B.encounter import Encounter
from fhir.resources.R4B.patient import Patient

from hl7_fhir_bridge.config import Settings
from hl7_fhir_bridge.fhir.datetimes import to_fhir_datetime
from hl7_fhir_bridge.fhir.mapping import REMOVE, map_encounter, map_patient, message_time
from hl7_fhir_bridge.fhir.merge import merge_encounter, merge_patient
from hl7_fhir_bridge.hl7.datatypes import parse_dtm
from hl7_fhir_bridge.hl7.parser import parse

SAMPLES = Path(__file__).parent.parent / "samples"
SETTINGS = Settings(identifier_systems={"GENHOSP^MR": "http://genhosp.example.org/mrn"})
MRN = "http://genhosp.example.org/mrn"


def load(name: str):
    return parse((SAMPLES / f"{name}.hl7").read_bytes().decode())


def patient_from(sample: str) -> dict:
    resource = merge_patient(None, map_patient(load(sample), SETTINGS), newer=True)
    Patient.model_validate(resource)  # raises if the resource is not valid FHIR
    return resource


def encounter_from(sample: str, stored: dict | None = None, newer: bool = True) -> dict:
    update = map_encounter(load(sample), SETTINGS)
    resource = merge_encounter(stored, update, "pat-1", newer)
    Encounter.model_validate(resource)
    return resource


def test_admit_patient():
    assert patient_from("adt_a01_admit") == {
        "resourceType": "Patient",
        "identifier": [
            {
                "system": MRN,
                "value": "MRN100001",
                "type": {
                    "coding": [
                        {"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": "MR"}
                    ]
                },
                "use": "usual",
            }
        ],
        "name": [{"family": "TESTPATIENT", "given": ["ALEX", "J"]}],
        "gender": "female",
        "birthDate": "1980-04-15",
        "address": [
            {
                "line": ["100 MAIN ST"],
                "city": "SPRINGFIELD",
                "state": "MA",
                "postalCode": "01101",
                "country": "USA",
            }
        ],
        "telecom": [{"system": "phone", "value": "+1-413-555-0101", "use": "home"}],
        "communication": [
            {
                "language": {"coding": [{"system": "urn:ietf:bcp:47", "code": "en"}]},
                "preferred": True,
            }
        ],
    }


def test_admit_encounter():
    assert encounter_from("adt_a01_admit") == {
        "resourceType": "Encounter",
        "identifier": [{"system": "urn:hl7-fhir-bridge:id:GENHOSP:VN", "value": "V500001"}],
        "class": {
            "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
            "code": "IMP",
            "display": "inpatient encounter",
        },
        "period": {"start": "2026-12-07T08:25:00-05:00"},
        "location": [{"location": {"display": "4W, room 401, bed A"}, "status": "active"}],
        "participant": [
            {
                "type": [
                    {
                        "coding": [
                            {
                                "system": "http://terminology.hl7.org/CodeSystem/v3-ParticipationType",
                                "code": "ATND",
                                "display": "attender",
                            }
                        ]
                    }
                ],
                "individual": {"identifier": {"value": "1234"}, "display": "DR SAM CAREGIVER"},
            }
        ],
        "serviceType": {
            "coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0069", "code": "MED"}]
        },
        "subject": {"reference": "Patient/pat-1"},
        "status": "in-progress",
    }


def test_messy_patient():
    patient = patient_from("adt_a01_messy")
    # Three PID-3 repetitions, one without an ID: two identifiers. The MR one is the key.
    assert [i["value"] for i in patient["identifier"]] == ["MRN100002", "900222"]
    assert map_patient(load("adt_a01_messy"), SETTINGS).key == (MRN, "MRN100002")
    assert patient["name"] == [
        {"use": "official", "family": "SAMPLE-RIVERA", "given": ["MARIA"]},
        {"use": "maiden", "family": "RIVERA", "given": ["MARIA"]},
    ]
    assert patient["birthDate"] == "1975"  # year only stays year only
    assert patient["gender"] == "unknown"  # sex code X is not in HL7 table 0001
    assert patient["address"][0]["line"] == ["12 OAK ST & ELM ST", "REAR UNIT"]
    assert "communication" not in patient  # PID-15 was an explicit null


def test_messy_encounter_without_utc_offset_uses_source_timezone():
    encounter = encounter_from("adt_a01_messy")
    assert encounter["class"]["code"] == "EMER"
    assert encounter["period"]["start"] == "2026-12-07T11:50:00-05:00"


def test_explicit_null_becomes_remove():
    update = map_patient(load("adt_a01_messy"), SETTINGS)
    assert update.elements["communication"] is REMOVE


def test_discharge_finishes_the_encounter():
    admitted = encounter_from("adt_a01_admit")
    discharged = encounter_from("adt_a03_discharge", stored=admitted)
    assert discharged["status"] == "finished"
    assert discharged["period"] == {
        "start": "2026-12-07T08:25:00-05:00",
        "end": "2026-12-10T10:45:00-05:00",
    }
    assert discharged["location"][0]["status"] == "completed"


def test_late_admit_does_not_reopen_a_discharged_encounter():
    discharged = encounter_from("adt_a03_discharge")
    late_admit = encounter_from("adt_a01_admit", stored=discharged, newer=False)
    assert late_admit["status"] == "finished"
    assert late_admit["location"][0]["status"] == "completed"


def test_late_admit_fills_in_missing_data():
    discharge = load("adt_a03_discharge")
    first_seen = merge_encounter(
        None,
        map_encounter(discharge, SETTINGS),
        "pat-1",
        newer=True,
    )
    del first_seen["period"]["start"]  # as if the A03 had not carried the admit time
    late_admit = encounter_from("adt_a01_admit", stored=first_seen, newer=False)
    assert late_admit["period"]["start"] == "2026-12-07T08:25:00-05:00"


def test_update_replaces_demographics():
    admitted = patient_from("adt_a01_admit")
    update = map_patient(load("adt_a08_update"), SETTINGS)
    updated = merge_patient(admitted, update, newer=True)
    assert updated["address"][0]["line"] == ["22 RIVER RD", "APT 3"]
    assert updated["telecom"][0]["value"] == "+1-413-555-0199"


def test_stale_update_changes_nothing():
    current = patient_from("adt_a08_update")
    stale = map_patient(load("adt_a01_admit"), SETTINGS)
    assert merge_patient(current, stale, newer=False) == current


def test_stale_null_does_not_remove():
    current = patient_from("adt_a01_admit")
    stale = map_patient(load("adt_a01_messy"), SETTINGS)
    assert merge_patient(current, stale, newer=False)["communication"]


def test_newer_null_removes():
    current = patient_from("adt_a01_admit")
    update = map_patient(load("adt_a01_messy"), SETTINGS)
    assert "communication" not in merge_patient(current, update, newer=True)


def test_update_first_creates_an_in_progress_encounter():
    assert encounter_from("adt_a08_update")["status"] == "in-progress"


def test_message_time_prefers_evn_2():
    msg = parse(
        r"MSH|^~\&|S|F|R|F|20261207100000-0500||ADT^A08|C1|P|2.5.1"
        + "\rEVN|A08|20261207090000-0500"
    )
    assert message_time(msg, SETTINGS).hour == 9


@pytest.mark.parametrize(
    "value, expected",
    [
        ("19800415", "1980-04-15"),
        ("202612071150", "2026-12-07T11:50:00-05:00"),  # winter: EST
        ("202607041150", "2026-07-04T11:50:00-04:00"),  # summer: EDT
        ("20261207115030.25+0100", "2026-12-07T11:50:30.25+01:00"),
        ("2026120711", "2026-12-07T11:00:00-05:00"),  # FHIR needs minutes and seconds
    ],
)
def test_fhir_datetime(value, expected):
    assert to_fhir_datetime(parse_dtm(value), ZoneInfo("America/New_York")) == expected
