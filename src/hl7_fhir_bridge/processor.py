"""Handle one inbound message from start to finish.

    parse + validate -> (duplicate?) -> map to FHIR -> merge with stored data -> save -> ACK

Everything happens in one database transaction, and the ACK is returned only after it commits.
If the database is down, no ACK is sent at all, so the sender keeps the message and retries.
Answering AA before the data is safely stored would tell the sender it can forget a message we
might lose.

Logs never contain message content, only IDs and outcomes: real ADT messages carry patient data.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from uuid import UUID, uuid4

from .config import Settings
from .fhir.mapping import map_encounter, map_patient, message_time
from .fhir.merge import merge_encounter, merge_patient
from .hl7.ack import Acknowledgement, acknowledge, build_ack
from .hl7.parser import Message
from .hl7.validate import AckCode, ErrorCode, Issue, Severity, ValidationResult
from .store import Store, Transaction, issues_to_json

log = logging.getLogger(__name__)


@dataclass
class Outcome:
    ack: str
    ack_code: AckCode
    message_id: int | None = None  # None for a duplicate: nothing new was stored
    duplicate: bool = False
    dead_letter_id: int | None = None
    patient_id: UUID | None = None
    encounter_id: UUID | None = None


class VisitConflict(Exception):
    """The visit number already belongs to a different patient."""


class Processor:
    def __init__(self, store: Store, settings: Settings):
        self.store = store
        self.settings = settings

    def handle(self, raw: str, *, resolves_dead_letter: int | None = None) -> Outcome:
        acknowledgement = acknowledge(raw)
        message = acknowledgement.message
        facility = message.get("MSH-4") if message else ""
        control_id = message.control_id if message else None

        with self.store.transaction() as tx:
            if message and control_id:
                tx.lock("message", facility, control_id)
                previous_ack = tx.processed_ack(facility, control_id)
                if previous_ack is not None:
                    # A retry of a message we already processed: answer exactly as before and
                    # change nothing, so a sender that retries after a timeout does no harm.
                    outcome = Outcome(previous_ack, AckCode.ACCEPT, duplicate=True)
                    _record(outcome, message)
                    return outcome

            patient_id = encounter_id = None
            if acknowledgement.result.accepted:
                try:
                    # A savepoint: if the visit conflicts, the patient changes made just
                    # before are rolled back too, and only the dead letter is stored.
                    with tx.savepoint():
                        patient_id, encounter_id = self._apply(tx, message)
                except VisitConflict as conflict:
                    acknowledgement = _with_error(acknowledgement, str(conflict))

            result = acknowledgement.result
            message_id = tx.insert_message(
                sending_facility=facility,
                control_id=control_id,
                event=message.event if message else None,
                status="processed" if result.accepted else "dead_letter",
                ack_code=result.ack_code.value,
                ack=acknowledgement.text,
                raw=raw,
            )
            dead_letter_id = None
            if not result.accepted:
                dead_letter_id = tx.insert_dead_letter(message_id, issues_to_json(result.issues))
            elif resolves_dead_letter is not None:
                tx.resolve_dead_letter(resolves_dead_letter, message_id)

        outcome = Outcome(
            acknowledgement.text,
            result.ack_code,
            message_id,
            dead_letter_id=dead_letter_id,
            patient_id=patient_id,
            encounter_id=encounter_id,
        )
        _record(outcome, message)
        return outcome

    def _apply(self, tx: Transaction, message: Message) -> tuple[UUID, UUID]:
        when = message_time(message, self.settings)
        now = tx.now()

        patient_update = map_patient(message, self.settings)
        tx.lock("patient", *patient_update.key)
        stored = tx.patient(*patient_update.key)
        newer = stored is None or when >= stored.last_event_at
        patient_id = stored.id if stored else uuid4()
        resource = merge_patient(stored.resource if stored else None, patient_update, newer)
        version = stored.version + 1 if stored else 1
        _set_meta(resource, patient_id, version, now)
        last_event = max(when, stored.last_event_at) if stored else when
        tx.save_patient(patient_id, patient_update.key, resource, version, last_event)

        encounter_update = map_encounter(message, self.settings)
        tx.lock("encounter", *encounter_update.key)
        stored = tx.encounter(*encounter_update.key)
        if stored and stored.patient_id != patient_id:
            raise VisitConflict(
                f"visit {encounter_update.key[1]} already belongs to another patient"
            )
        newer = stored is None or when >= stored.last_event_at
        encounter_id = stored.id if stored else uuid4()
        resource = merge_encounter(
            stored.resource if stored else None, encounter_update, str(patient_id), newer
        )
        version = stored.version + 1 if stored else 1
        _set_meta(resource, encounter_id, version, now)
        last_event = max(when, stored.last_event_at) if stored else when
        tx.save_encounter(
            encounter_id, encounter_update.key, patient_id, resource, version, last_event
        )
        return patient_id, encounter_id


def _set_meta(resource: dict, resource_id: UUID, version: int, now) -> None:
    resource["id"] = str(resource_id)
    resource["meta"] = {"versionId": str(version), "lastUpdated": now.isoformat()}


def _with_error(acknowledgement: Acknowledgement, text: str) -> Acknowledgement:
    issue = Issue(ErrorCode.DUPLICATE_KEY, Severity.ERROR, "PV1-19", text)
    result = ValidationResult(AckCode.ERROR, [*acknowledgement.result.issues, issue])
    message = acknowledgement.message
    return Acknowledgement(build_ack(message, result), message, result)


def _record(outcome: Outcome, message: Message | None) -> None:
    """Log the outcome. On AWS, also as a CloudWatch metric in Embedded Metric Format: a JSON
    log line that CloudWatch turns into metrics without any API calls."""
    fields = {
        "event": message.event if message else None,
        "control_id": message.control_id if message else None,
        "ack_code": outcome.ack_code.value,
        "duplicate": outcome.duplicate,
        "dead_letter_id": outcome.dead_letter_id,
    }
    if os.environ.get("EMIT_EMF_METRICS") != "1":
        log.info("message handled %s", fields)
        return
    metrics = {"Messages": 1, "DeadLetters": 1 if outcome.dead_letter_id else 0}
    print(
        json.dumps(
            {
                "_aws": {
                    "Timestamp": int(time.time() * 1000),
                    "CloudWatchMetrics": [
                        {
                            "Namespace": "HL7FhirBridge",
                            "Dimensions": [[]],
                            "Metrics": [{"Name": name, "Unit": "Count"} for name in metrics],
                        }
                    ],
                },
                **metrics,
                **fields,
            }
        )
    )
