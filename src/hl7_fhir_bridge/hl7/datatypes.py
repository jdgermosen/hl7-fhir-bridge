"""HL7 v2 date/time values (the DTM, DT and TS data types).

HL7 writes dates and times as digits with optional precision and an optional UTC offset:

    1980            year only
    19800415        a date
    202612070830    date, hour and minute
    20261207083000.1234-0500   down to fractions of a second, with an offset

Senders often leave out the parts they don't know, so the precision has to be kept: a birth
date of "1980" must not turn into 1 January 1980.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

DTM = re.compile(
    r"^(?P<year>\d{4})(?P<month>\d{2})?(?P<day>\d{2})?(?P<hour>\d{2})?(?P<minute>\d{2})?"
    r"(?P<second>\d{2})?(?P<fraction>\.\d{1,4})?(?P<offset>[+-]\d{4})?$"
)


@dataclass(frozen=True)
class HL7DateTime:
    year: int
    month: int | None = None
    day: int | None = None
    hour: int | None = None
    minute: int | None = None
    second: int | None = None
    fraction: str | None = None  # kept as text (".1234") so no precision is invented
    offset: str | None = None  # "-0500", or None if the sender did not say

    @property
    def has_time(self) -> bool:
        return self.hour is not None


def parse_dtm(value: str) -> HL7DateTime:
    """Parse an HL7 date/time. Raises ValueError if it is malformed or not a real date."""
    match = DTM.match(value.strip())
    if not match:
        raise ValueError(f"not an HL7 date/time: {value!r}")
    parts = match.groupdict()
    if parts["fraction"] and parts["second"] is None:
        raise ValueError(f"fractional seconds without seconds: {value!r}")

    numbers = {
        key: int(parts[key]) if parts[key] is not None else None
        for key in ("year", "month", "day", "hour", "minute", "second")
    }
    # Let datetime check the calendar (month 13, February 30, hour 25 ...).
    datetime(
        numbers["year"],
        numbers["month"] or 1,
        numbers["day"] or 1,
        numbers["hour"] or 0,
        numbers["minute"] or 0,
        numbers["second"] or 0,
    )
    offset = parts["offset"]
    if offset and (int(offset[1:3]) > 14 or int(offset[3:5]) > 59):
        raise ValueError(f"UTC offset out of range: {value!r}")

    return HL7DateTime(**numbers, fraction=parts["fraction"], offset=offset)
