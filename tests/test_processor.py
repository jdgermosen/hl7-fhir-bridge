"""Processing against a real Postgres: duplicates, ordering, conflicts, dead letters."""

from concurrent.futures import ThreadPoolExecutor

from fhir.resources.R4B.encounter import Encounter
from fhir.resources.R4B.patient import Patient

from hl7_fhir_bridge.hl7.validate import AckCode
from hl7_fhir_bridge.processor import Processor

from .conftest import SETTINGS, sample


def count(store, table: str, where: str = "true") -> int:
    with store.transaction() as tx:
        return tx._conn.execute(f"SELECT count(*) AS n FROM {table} WHERE {where}").fetchone()["n"]


def test_admit_update_discharge(store):
    processor = Processor(store, SETTINGS)
    admit = processor.handle(sample("adt_a01_admit"))
    processor.handle(sample("adt_a08_update"))
    discharge = processor.handle(sample("adt_a03_discharge"))

    assert {admit.ack_code, discharge.ack_code} == {AckCode.ACCEPT}
    assert admit.patient_id == discharge.patient_id
    assert admit.encounter_id == discharge.encounter_id

    patient = store.get_patient(admit.patient_id)
    encounter = store.get_encounter(admit.encounter_id)
    Patient.model_validate(patient)
    Encounter.model_validate(encounter)
    assert patient["meta"]["versionId"] == "3"
    # The A03 is newer than the A08 and carries the original address again, so it wins.
    assert patient["address"][0]["line"] == ["100 MAIN ST"]
    assert encounter["status"] == "finished"
    assert encounter["subject"] == {"reference": f"Patient/{admit.patient_id}"}
    assert encounter["period"]["end"] == "2026-12-10T10:45:00-05:00"
    assert count(store, "messages") == 3


def test_duplicate_returns_the_same_ack_and_changes_nothing(store):
    processor = Processor(store, SETTINGS)
    first = processor.handle(sample("adt_a01_admit"))
    second = processor.handle(sample("adt_a01_admit"))
    assert second.duplicate
    assert second.ack == first.ack
    assert count(store, "messages") == 1
    assert store.get_patient(first.patient_id)["meta"]["versionId"] == "1"


def test_simultaneous_duplicates_are_processed_once(store):
    processor = Processor(store, SETTINGS)
    with ThreadPoolExecutor(max_workers=5) as pool:
        outcomes = list(pool.map(lambda _: processor.handle(sample("adt_a01_admit")), range(5)))
    assert {o.ack_code for o in outcomes} == {AckCode.ACCEPT}
    assert sum(not o.duplicate for o in outcomes) == 1
    assert count(store, "messages") == 1
    assert count(store, "patients") == 1


def test_a_failed_message_can_be_resent_with_the_same_control_id(store):
    processor = Processor(store, SETTINGS)
    bad = sample("adt_a03_discharge").replace("|20261210104500-0500", "|")
    assert processor.handle(bad).ack_code is AckCode.ERROR
    assert processor.handle(sample("adt_a03_discharge")).ack_code is AckCode.ACCEPT
    assert count(store, "messages", "control_id = 'MSG00003'") == 2


def test_discharge_before_admit(store):
    processor = Processor(store, SETTINGS)
    discharge = processor.handle(sample("adt_a03_discharge"))
    late_admit = processor.handle(sample("adt_a01_admit"))
    assert late_admit.encounter_id == discharge.encounter_id
    encounter = store.get_encounter(discharge.encounter_id)
    assert encounter["status"] == "finished"  # the late admit did not reopen it
    assert encounter["period"]["start"] == "2026-12-07T08:25:00-05:00"


def test_late_admit_does_not_undo_a_newer_update(store):
    processor = Processor(store, SETTINGS)
    update = processor.handle(sample("adt_a08_update"))
    processor.handle(sample("adt_a01_admit"))  # older than the update
    patient = store.get_patient(update.patient_id)
    assert patient["address"][0]["line"] == ["22 RIVER RD", "APT 3"]
    assert patient["meta"]["versionId"] == "2"


def test_visit_number_of_another_patient_is_rejected_and_rolled_back(store):
    processor = Processor(store, SETTINGS)
    processor.handle(sample("adt_a01_admit"))
    other_patient = (
        sample("adt_a01_admit")
        .replace("MSG00001", "MSG00099")
        .replace("MRN100001", "MRN199999")
        .replace("TESTPATIENT^ALEX", "OTHERPATIENT^JO")
    )
    outcome = processor.handle(other_patient)
    assert outcome.ack_code is AckCode.ERROR
    assert "ERR||PV1^1^19|205^visit V500001 already belongs to another patient" in outcome.ack
    # The savepoint rolled back the new patient along with the failed encounter.
    assert count(store, "patients") == 1
    assert count(store, "dead_letters") == 1


def test_rejected_and_unparseable_messages_become_dead_letters(store):
    processor = Processor(store, SETTINGS)
    processor.handle(sample("bad_unsupported_order"))
    processor.handle("not an HL7 message")
    letters = store.dead_letters()
    assert [(d["ack_code"], d["issues"][0]["code"]) for d in letters] == [("AR", 200), ("AR", 100)]
    assert letters[1]["control_id"] is None


def test_reprocessing_with_a_correction_resolves_the_dead_letter(store):
    processor = Processor(store, SETTINGS)
    failed = processor.handle(sample("bad_missing_patient_id"))
    corrected = sample("bad_missing_patient_id").replace(
        "|1||||", "|1||MRN100005^^^GENHOSP^MR||", 1
    )
    outcome = processor.handle(corrected, resolves_dead_letter=failed.dead_letter_id)
    assert outcome.ack_code is AckCode.ACCEPT
    letter = store.dead_letter(failed.dead_letter_id)
    assert letter["status"] == "resolved"
    assert letter["resolved_message_id"] == outcome.message_id
    assert store.dead_letters() == []
