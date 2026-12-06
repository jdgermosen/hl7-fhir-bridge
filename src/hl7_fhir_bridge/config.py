"""Settings, read from environment variables.

DATABASE_URL        Postgres connection string, e.g. postgresql://user:pass@host/db
API_KEY             key that clients must send in the X-API-Key header
SOURCE_TIMEZONE     time zone of the sending system, for times sent without a UTC offset
                    (default America/New_York)
IDENTIFIER_SYSTEMS  JSON map of "AUTHORITY^TYPE" to FHIR identifier system URI,
                    e.g. {"GENHOSP^MR": "http://genhosp.example.org/mrn"}

On AWS the database password and API key come from Secrets Manager instead (see aws_lambda.py).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Settings:
    source_timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo("America/New_York"))
    identifier_systems: dict[str, str] = field(default_factory=dict)

    def identifier_system(self, assigning_authority: str, identifier_type: str) -> str:
        """The FHIR identifier system for an HL7 identifier (CX.4 authority, CX.5 type).

        The type is part of the key because one authority issues several kinds of numbers: a
        hospital's medical record number 1001 and its visit number 1001 are different things.
        A real integration maps each pair to the URI or OID the organization registered;
        unmapped pairs get a placeholder URN.
        """
        authority = assigning_authority or "unknown"
        kind = identifier_type or "ID"
        return self.identifier_systems.get(
            f"{authority}^{kind}", f"urn:hl7-fhir-bridge:id:{authority}:{kind}"
        )

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            source_timezone=ZoneInfo(os.environ.get("SOURCE_TIMEZONE", "America/New_York")),
            identifier_systems=json.loads(os.environ.get("IDENTIFIER_SYSTEMS", "{}")),
        )
