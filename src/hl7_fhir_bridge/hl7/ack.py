"""Build the HL7 ACK that answers every inbound message.

The sending system waits for an ACK before it sends the next message. The ACK says whether the
message was accepted (AA), had errors (AE) or was rejected (AR), echoes the sender's message
control ID so the sender can match it up, and lists each problem in an ERR segment.

    MSH|^~\\&|HL7_FHIR_BRIDGE|BRIDGE|ADT_SENDER|GENHOSP|20261207133000+0000||ACK^A01^ACK|...
    MSA|AE|MSG00005
    ERR||PID^1^3|101^patient identifier is required^HL70357|E
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from .parser import Delimiters, HL7ParseError, Message, escape, parse
from .validate import AckCode, ErrorCode, Issue, Severity, ValidationResult, validate

DEFAULT_VERSION = "2.5.1"


@dataclass
class Acknowledgement:
    text: str  # the ACK to send back, segments separated by \r
    message: Message | None  # None if the inbound text could not be parsed
    result: ValidationResult


def acknowledge(
    raw: str, *, now: datetime | None = None, control_id: str | None = None
) -> Acknowledgement:
    """Parse, validate and answer one inbound message."""
    try:
        message = parse(raw)
    except HL7ParseError as error:
        result = ValidationResult(
            AckCode.REJECT, [Issue(ErrorCode.SEGMENT_SEQUENCE, Severity.ERROR, "", str(error))]
        )
        return Acknowledgement(build_ack(None, result, now, control_id), None, result)
    result = validate(message)
    return Acknowledgement(build_ack(message, result, now, control_id), message, result)


def build_ack(
    original: Message | None,
    result: ValidationResult,
    now: datetime | None = None,
    control_id: str | None = None,
) -> str:
    d = original.delimiters if original else Delimiters()
    now = now or datetime.now(UTC)
    # MSH-10 is at most 20 characters in HL7 2.5.
    control_id = control_id or uuid.uuid4().hex[:20]

    def copy(n: int) -> str:
        return original.raw_field("MSH", n) if original else ""

    event = original.event if original else ""
    msh = [
        "MSH",
        d.encoding_characters,
        copy(5),  # we are the receiving application, so we answer as the sender ...
        copy(6),
        copy(3),  # ... and address the ACK to whoever sent the message
        copy(4),
        now.strftime("%Y%m%d%H%M%S%z"),
        "",
        d.component.join(["ACK", escape(event, d), "ACK"]) if event else "ACK",
        escape(control_id, d),
        copy(11) or "P",
        copy(12) or DEFAULT_VERSION,
    ]
    segments = [
        d.field.join(msh),
        d.field.join(["MSA", result.ack_code.value, copy(10)]),
    ]
    segments += [_err_segment(issue, d) for issue in result.issues]
    return "\r".join(segments) + "\r"


def _err_segment(issue: Issue, d: Delimiters) -> str:
    # ERR-2 points at the problem as segment^occurrence^field, e.g. PID^1^3 for PID-3.
    location = ""
    if issue.location:
        segment, _, field = issue.location.partition("-")
        location = d.component.join([segment, "1", field]) if field else segment
    code = d.component.join([str(issue.code.value), escape(issue.text, d), "HL70357"])
    return d.field.join(["ERR", "", location, code, issue.severity.value])
