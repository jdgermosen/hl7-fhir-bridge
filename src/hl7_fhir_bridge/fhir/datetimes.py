"""Convert HL7 date/times to FHIR date, dateTime and Python datetimes.

FHIR accepts partial dates ("1980", "1980-04"), so precision carries over. But a FHIR dateTime
that includes a time must also include seconds and a UTC offset. HL7 senders often leave the
offset out, so a missing offset is filled in from the sending system's time zone (a setting),
using the offset that was in effect on that date (daylight saving time included).
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from ..hl7.datatypes import HL7DateTime


def to_fhir_date(value: HL7DateTime) -> str:
    parts = [f"{value.year:04d}"]
    if value.month is not None:
        parts.append(f"{value.month:02d}")
        if value.day is not None:
            parts.append(f"{value.day:02d}")
    return "-".join(parts)


def to_fhir_datetime(value: HL7DateTime, default_tz: ZoneInfo) -> str:
    if not value.has_time:
        return to_fhir_date(value)
    time = f"{value.hour:02d}:{value.minute or 0:02d}:{value.second or 0:02d}"
    return f"{to_fhir_date(value)}T{time}{value.fraction or ''}{_offset(value, default_tz)}"


def to_datetime(value: HL7DateTime, default_tz: ZoneInfo) -> datetime:
    """A timezone-aware datetime, for comparing which message is newer. Missing parts count
    as the start of the period (a date alone is midnight)."""
    local = datetime(
        value.year,
        value.month or 1,
        value.day or 1,
        value.hour or 0,
        value.minute or 0,
        value.second or 0,
    )
    if value.offset:
        return datetime.fromisoformat(local.isoformat() + _iso_offset(value.offset))
    return local.replace(tzinfo=default_tz)


def _offset(value: HL7DateTime, default_tz: ZoneInfo) -> str:
    if value.offset:
        return _iso_offset(value.offset)
    return _iso_offset(to_datetime(value, default_tz).strftime("%z"))


def _iso_offset(hhmm: str) -> str:
    """'-0500' -> '-05:00'"""
    return f"{hhmm[:3]}:{hhmm[3:]}"
