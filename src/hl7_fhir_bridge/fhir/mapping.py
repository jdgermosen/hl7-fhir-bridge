"""Map an accepted ADT message to FHIR R4 Patient and Encounter elements.

The mapping produces *updates*, not finished resources. Each update says, element by element,
what the message sent:

- a value: set it
- REMOVE: the sender sent an explicit null ("") and wants the value cleared
- no entry: the field was empty, which in HL7 means "not sent", so the stored value stays

merge.py then applies the update to whatever is already stored. Keeping those two steps apart is
what makes A08 updates and out-of-order messages manageable.

The field-by-field mapping table is in the README.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..config import Settings
from ..hl7.datatypes import parse_dtm
from ..hl7.parser import HL7_NULL, Message, Repetition, Segment, pick
from .datetimes import to_datetime, to_fhir_date, to_fhir_datetime


class _Remove:
    def __repr__(self) -> str:
        return "REMOVE"


REMOVE: Any = _Remove()

V2_0203 = "http://terminology.hl7.org/CodeSystem/v2-0203"  # identifier type
V2_0069 = "http://terminology.hl7.org/CodeSystem/v2-0069"  # hospital service
V3_ACT_CODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
V3_NULL_FLAVOR = "http://terminology.hl7.org/CodeSystem/v3-NullFlavor"
V3_PARTICIPATION = "http://terminology.hl7.org/CodeSystem/v3-ParticipationType"
BCP_47 = "urn:ietf:bcp:47"

# HL7 table 0001 -> FHIR administrative-gender
GENDER = {"M": "male", "F": "female", "O": "other", "A": "other", "U": "unknown", "N": "unknown"}
# HL7 table 0200 -> FHIR name-use
NAME_USE = {"L": "official", "D": "usual", "M": "maiden", "N": "nickname", "B": "old"}
# HL7 table 0190 -> FHIR address-use / address-type
ADDRESS_USE = {"H": "home", "B": "work", "O": "work", "C": "temp", "BA": "old"}
ADDRESS_TYPE = {"M": "postal"}
# HL7 tables 0201 (use) and 0202 (equipment) -> FHIR contact-point-use / contact-point-system
TELECOM_USE = {"PRN": "home", "WPN": "work", "VHN": "temp"}
TELECOM_SYSTEM = {"PH": "phone", "CP": "phone", "FX": "fax", "BP": "pager", "Internet": "email"}
# HL7 table 0004 (patient class) -> v3 ActCode encounter class
ENCOUNTER_CLASS = {
    "I": ("IMP", "inpatient encounter"),
    "E": ("EMER", "emergency"),
    "O": ("AMB", "ambulatory"),
    "R": ("AMB", "ambulatory"),
    "C": ("AMB", "ambulatory"),
    "P": ("PRENC", "pre-admission"),
    "B": ("IMP", "inpatient encounter"),
}
EVENT_STATUS = {"A01": "in-progress", "A03": "finished", "A08": None}

Elements = dict[str, Any]


@dataclass
class PatientUpdate:
    key: tuple[str, str]  # (identifier system, value) used to find the stored patient
    elements: Elements


@dataclass
class EncounterUpdate:
    key: tuple[str, str]  # (identifier system, visit number)
    status: str | None  # None: this event says nothing about the status (A08)
    elements: Elements


def message_time(msg: Message, settings: Settings) -> datetime:
    """When the event happened: EVN-2 (recorded date/time), else MSH-7 (message date/time).

    Used to tell whether a message is newer than what is stored.
    """
    for path in ("EVN-2", "MSH-7"):
        value = msg.get(path)
        if value:
            try:
                return to_datetime(parse_dtm(value), settings.source_timezone)
            except ValueError:
                continue
    raise ValueError("message has no valid EVN-2 or MSH-7 date/time")


# ---------------------------------------------------------------- Patient


def map_patient(msg: Message, settings: Settings) -> PatientUpdate:
    pid = _segment(msg, "PID")
    elements: Elements = {}

    identifiers = [_identifier(rep, settings) for rep in pid.repetitions(3) if pick(rep, 1)]
    elements["identifier"] = identifiers
    # The medical record number (type MR) identifies the patient; else the first identifier.
    key_identifier = next((i for i in identifiers if _identifier_type(i) == "MR"), identifiers[0])
    key = (key_identifier["system"], key_identifier["value"])

    _set(elements, "name", pid, 5, lambda reps: _list(_human_name, reps))
    _set(elements, "gender", pid, 8, lambda reps: GENDER.get(pick(reps[0]).upper(), "unknown"))
    _set(elements, "birthDate", pid, 7, lambda reps: to_fhir_date(parse_dtm(pick(reps[0]))))
    _set(elements, "address", pid, 11, lambda reps: _list(_address, reps))
    _set(elements, "telecom", pid, 13, lambda reps: _list(_contact_point, reps))
    _set(elements, "communication", pid, 15, lambda reps: _list(_language, reps))
    return PatientUpdate(key, elements)


def _identifier(rep: Repetition, settings: Settings) -> dict:
    identifier: dict[str, Any] = {
        "system": settings.identifier_system(pick(rep, 4), pick(rep, 5)),
        "value": pick(rep, 1),
    }
    type_code = pick(rep, 5)
    if type_code:
        identifier["type"] = {"coding": [{"system": V2_0203, "code": type_code}]}
        if type_code == "MR":
            identifier["use"] = "usual"
    return identifier


def _identifier_type(identifier: dict) -> str:
    return identifier.get("type", {}).get("coding", [{}])[0].get("code", "")


def _human_name(rep: Repetition) -> dict | None:
    family = pick(rep, 1)
    given = [g for g in (pick(rep, 2), pick(rep, 3)) if g]
    if not family and not given:
        return None
    name: dict[str, Any] = {}
    use = NAME_USE.get(pick(rep, 7))
    if use:
        name["use"] = use
    if family:
        name["family"] = family
    if given:
        name["given"] = given
    if pick(rep, 5):
        name["prefix"] = [pick(rep, 5)]
    if pick(rep, 4):
        name["suffix"] = [pick(rep, 4)]
    return name


def _address(rep: Repetition) -> dict | None:
    address: dict[str, Any] = {}
    use = ADDRESS_USE.get(pick(rep, 7))
    if use:
        address["use"] = use
    if pick(rep, 7) in ADDRESS_TYPE:
        address["type"] = ADDRESS_TYPE[pick(rep, 7)]
    lines = [line for line in (pick(rep, 1), pick(rep, 2)) if line]
    if lines:
        address["line"] = lines
    for index, element in ((3, "city"), (4, "state"), (5, "postalCode"), (6, "country")):
        if pick(rep, index):
            address[element] = pick(rep, index)
    return address if any(k not in ("use", "type") for k in address) else None


def _contact_point(rep: Repetition) -> dict | None:
    use_code, equipment = pick(rep, 2), pick(rep, 3)
    if use_code == "NET" or equipment == "Internet":
        value, system = pick(rep, 4), "email"
    else:
        value, system = _phone_number(rep), TELECOM_SYSTEM.get(equipment, "phone")
    if not value:
        return None
    contact: dict[str, Any] = {"system": system, "value": value}
    use = "mobile" if equipment == "CP" else TELECOM_USE.get(use_code)
    if use:
        contact["use"] = use
    return contact


def _phone_number(rep: Repetition) -> str:
    country, area, local, extension = (pick(rep, i) for i in (5, 6, 7, 8))
    if not local:
        return pick(rep, 1)  # older senders put the whole number in XTN.1
    if len(local) == 7:
        local = f"{local[:3]}-{local[3:]}"
    number = "-".join(part for part in (area, local) if part)
    if country:
        number = f"+{country}-{number}"
    return f"{number} ext. {extension}" if extension else number


def _language(rep: Repetition) -> dict | None:
    code = pick(rep, 1)
    if not code:
        return None
    return {"language": {"coding": [{"system": BCP_47, "code": code.lower()}]}, "preferred": True}


# ---------------------------------------------------------------- Encounter


def map_encounter(msg: Message, settings: Settings) -> EncounterUpdate:
    pv1 = _segment(msg, "PV1")
    visit = pv1.repetitions(19)[0]
    # The visit number's assigning authority (CX.4) is often empty; the sending facility then
    # scopes it, so visit 1001 from two hospitals never becomes one encounter.
    system = settings.identifier_system(pick(visit, 4) or msg.get("MSH-4"), pick(visit, 5) or "VN")
    key = (system, pick(visit, 1))
    elements: Elements = {"identifier": [{"system": system, "value": key[1]}]}

    code, display = ENCOUNTER_CLASS.get(msg.get("PV1-2"), ("UNK", "unknown"))
    class_system = V3_NULL_FLAVOR if code == "UNK" else V3_ACT_CODE
    elements["class"] = {"system": class_system, "code": code, "display": display}

    tz = settings.source_timezone
    _set(elements, "period.start", pv1, 44, lambda r: to_fhir_datetime(parse_dtm(pick(r[0])), tz))
    _set(elements, "period.end", pv1, 45, lambda r: to_fhir_datetime(parse_dtm(pick(r[0])), tz))
    location_status = "completed" if msg.event == "A03" else "active"
    _set(elements, "location", pv1, 3, lambda r: _list(lambda x: _location(x, location_status), r))
    _set(elements, "participant", pv1, 7, lambda reps: _list(_attending, reps))
    _set(
        elements,
        "serviceType",
        pv1,
        10,
        lambda reps: {"coding": [{"system": V2_0069, "code": pick(reps[0])}]},
    )
    return EncounterUpdate(key, EVENT_STATUS[msg.event], elements)


def _location(rep: Repetition, status: str) -> dict | None:
    unit, room, bed = pick(rep, 1), pick(rep, 2), pick(rep, 3)
    parts = [unit, f"room {room}" if room else "", f"bed {bed}" if bed else ""]
    display = ", ".join(p for p in parts if p)
    if not display:
        return None
    # Only a display name: this service does not keep Location resources.
    return {"location": {"display": display}, "status": status}


def _attending(rep: Repetition) -> dict | None:
    doctor_id = pick(rep, 1)
    display = " ".join(p for p in (pick(rep, 6), pick(rep, 3), pick(rep, 2)) if p)
    if not doctor_id and not display:
        return None
    individual: dict[str, Any] = {}
    if doctor_id:
        individual["identifier"] = {"value": doctor_id}
    if display:
        individual["display"] = display
    return {
        "type": [{"coding": [{"system": V3_PARTICIPATION, "code": "ATND", "display": "attender"}]}],
        "individual": individual,
    }


# ---------------------------------------------------------------- helpers


def _segment(msg: Message, name: str) -> Segment:
    segment = msg.first(name)
    if segment is None:  # validation guarantees PID and PV1 before mapping runs
        raise ValueError(f"missing {name} segment")
    return segment


def _set(
    elements: Elements,
    path: str,
    segment: Segment,
    field: int,
    convert: Callable[[list[Repetition]], Any],
) -> None:
    reps = segment.repetitions(field)
    if not reps:
        return  # not sent: keep what is stored
    if len(reps) == 1 and pick(reps[0]) == HL7_NULL and len(reps[0]) == 1:
        elements[path] = REMOVE
        return
    value = convert(reps)
    if value not in (None, [], ""):
        elements[path] = value


def _list(convert: Callable[[Repetition], dict | None], reps: list[Repetition]) -> list[dict]:
    return [item for item in map(convert, reps) if item]
