"""Decide whether an ADT message can be accepted, and why not.

There are two kinds of failure, and the sender needs to know which one happened:

- Reject (AR): we cannot process this kind of message at all, e.g. an order message or an
  unsupported HL7 version. Resending it will never work.
- Error (AE): the message is the right kind, but its content is wrong or incomplete, e.g. no
  patient identifier. Someone has to fix the data at the source.

Warnings don't block a message; they are reported in the ACK so the sender can clean up its data.
Error codes come from HL7 table 0357.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum

from .datatypes import parse_dtm
from .parser import HL7_NULL, Message

SUPPORTED_EVENTS = {
    "A01": "admit a patient",
    "A03": "discharge a patient",
    "A08": "update patient information",
}
SUPPORTED_VERSIONS = {"2.3", "2.3.1", "2.4", "2.5", "2.5.1", "2.6", "2.7", "2.7.1", "2.8"}
# HL7 table 0001 (administrative sex) and table 0004 (patient class)
SEX_CODES = {"M", "F", "O", "U", "A", "N"}
PATIENT_CLASSES = {"E", "I", "O", "P", "R", "B", "C", "N", "U"}


class AckCode(StrEnum):
    ACCEPT = "AA"
    ERROR = "AE"
    REJECT = "AR"


class Severity(StrEnum):
    ERROR = "E"
    WARNING = "W"


class ErrorCode(IntEnum):
    """HL7 table 0357, message error condition codes."""

    SEGMENT_SEQUENCE = 100
    REQUIRED_FIELD_MISSING = 101
    DATA_TYPE_ERROR = 102
    TABLE_VALUE_NOT_FOUND = 103
    UNSUPPORTED_MESSAGE_TYPE = 200
    UNSUPPORTED_EVENT = 201
    UNSUPPORTED_VERSION = 203
    DUPLICATE_KEY = 205
    APPLICATION_INTERNAL_ERROR = 207


@dataclass(frozen=True)
class Issue:
    code: ErrorCode
    severity: Severity
    location: str  # e.g. "PID-3"; "" when it's about the whole message
    text: str


@dataclass
class ValidationResult:
    ack_code: AckCode
    issues: list[Issue] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.ack_code is AckCode.ACCEPT


def validate(msg: Message) -> ValidationResult:
    rejections = _check_message_kind(msg)
    if rejections:
        return ValidationResult(AckCode.REJECT, rejections)
    issues = _check_content(msg)
    has_errors = any(issue.severity is Severity.ERROR for issue in issues)
    return ValidationResult(AckCode.ERROR if has_errors else AckCode.ACCEPT, issues)


def _error(code: ErrorCode, location: str, text: str) -> Issue:
    return Issue(code, Severity.ERROR, location, text)


def _check_message_kind(msg: Message) -> list[Issue]:
    issues = []
    if not msg.control_id:
        issues.append(
            _error(ErrorCode.REQUIRED_FIELD_MISSING, "MSH-10", "message control ID is required")
        )
    message_type = msg.get("MSH-9.1")
    if message_type != "ADT":
        issues.append(
            _error(
                ErrorCode.UNSUPPORTED_MESSAGE_TYPE,
                "MSH-9",
                f"message type {message_type or '(empty)'} is not supported; only ADT is",
            )
        )
    elif msg.event not in SUPPORTED_EVENTS:
        issues.append(
            _error(
                ErrorCode.UNSUPPORTED_EVENT,
                "MSH-9",
                f"event {msg.event or '(empty)'} is not supported; "
                f"supported events: {', '.join(sorted(SUPPORTED_EVENTS))}",
            )
        )
    version = msg.get("MSH-12")
    if version not in SUPPORTED_VERSIONS:
        issues.append(
            _error(
                ErrorCode.UNSUPPORTED_VERSION,
                "MSH-12",
                f"HL7 version {version or '(empty)'} is not supported",
            )
        )
    return issues


def _check_content(msg: Message) -> list[Issue]:
    issues: list[Issue] = []
    pid = msg.first("PID")
    if pid is None:
        return [_error(ErrorCode.SEGMENT_SEQUENCE, "PID", "required segment PID is missing")]

    # PID-3 can repeat (medical record number, other hospitals' IDs ...). One is enough.
    if not any(rep and rep[0][0] for rep in pid.repetitions(3)):
        issues.append(
            _error(ErrorCode.REQUIRED_FIELD_MISSING, "PID-3", "patient identifier is required")
        )
    if not msg.get("PID-5.1") or msg.get("PID-5.1") == HL7_NULL:
        issues.append(
            _error(ErrorCode.REQUIRED_FIELD_MISSING, "PID-5", "patient family name is required")
        )
    issues += _check_datetime(msg, "PID-7", "birth date")

    sex = msg.get("PID-8")
    if sex and sex != HL7_NULL and sex not in SEX_CODES:
        issues.append(
            Issue(
                ErrorCode.TABLE_VALUE_NOT_FOUND,
                Severity.WARNING,
                "PID-8",
                f"unknown sex code {sex!r}; stored as unknown",
            )
        )

    if msg.first("PV1") is None:
        issues.append(_error(ErrorCode.SEGMENT_SEQUENCE, "PV1", "required segment PV1 is missing"))
        return issues

    patient_class = msg.get("PV1-2")
    if not patient_class:
        issues.append(
            _error(ErrorCode.REQUIRED_FIELD_MISSING, "PV1-2", "patient class is required")
        )
    elif patient_class not in PATIENT_CLASSES:
        issues.append(
            _error(
                ErrorCode.TABLE_VALUE_NOT_FOUND,
                "PV1-2",
                f"unknown patient class {patient_class!r}",
            )
        )
    # The visit number is what ties an admit, its updates and its discharge to one encounter.
    if not msg.get("PV1-19"):
        issues.append(
            _error(ErrorCode.REQUIRED_FIELD_MISSING, "PV1-19", "visit number is required")
        )
    issues += _check_datetime(msg, "PV1-44", "admit date/time")
    issues += _check_datetime(msg, "PV1-45", "discharge date/time", required=msg.event == "A03")
    return issues


def _check_datetime(msg: Message, path: str, label: str, required: bool = False) -> list[Issue]:
    value = msg.get(path)
    if not value or value == HL7_NULL:
        if required:
            return [_error(ErrorCode.REQUIRED_FIELD_MISSING, path, f"{label} is required")]
        return []
    try:
        parse_dtm(value)
    except ValueError:
        return [_error(ErrorCode.DATA_TYPE_ERROR, path, f"{label} {value!r} is not a valid date")]
    return []
