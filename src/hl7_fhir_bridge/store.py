"""Postgres storage, in plain SQL.

Concurrency: two messages about the same patient can arrive at the same moment (two Lambda
instances, two MLLP connections). Each transaction takes a Postgres advisory lock on the keys it
is about to read and write: the message ID, then the patient, then the encounter, always in that
order so two transactions can never wait on each other in a circle. A second message for the same
patient waits until the first has committed, then sees its result.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool


@dataclass
class StoredResource:
    id: UUID
    resource: dict
    version: int
    last_event_at: datetime
    patient_id: UUID | None = None  # encounters only


class Store:
    def __init__(self, conninfo: str, max_connections: int = 5):
        # Opened on first use, not at import: on AWS a paused Aurora database can take several
        # seconds to resume, longer than Lambda allows for starting a function.
        self._pool = ConnectionPool(
            conninfo,
            min_size=1,
            max_size=max_connections,
            open=False,
            kwargs={"row_factory": dict_row},
        )
        self._ready = False
        self._ready_lock = threading.Lock()

    def _connection(self):
        if not self._ready:
            with self._ready_lock:  # requests run in threads; only one of them sets up
                if not self._ready:
                    self._pool.open(wait=True, timeout=60)
                    self._migrate()
                    self._ready = True
        return self._pool.connection()

    def _migrate(self) -> None:
        schema = resources.files(__package__).joinpath("schema.sql").read_text()
        with self._pool.connection() as conn, conn.transaction():
            # Several instances may start at once; let one create the tables at a time.
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('schema', 0))")
            conn.execute(schema)

    @contextmanager
    def transaction(self) -> Iterator[Transaction]:
        with self._connection() as conn, conn.transaction():
            yield Transaction(conn)

    def close(self) -> None:
        self._pool.close()

    # ------------------------------------------------------------ reads

    def ping(self) -> None:
        with self._connection() as conn:
            conn.execute("SELECT 1")

    def get_patient(self, patient_id: UUID) -> dict | None:
        return self._one("SELECT resource FROM patients WHERE id = %s", patient_id)

    def find_patient(self, system: str, value: str) -> dict | None:
        return self._one(
            "SELECT resource FROM patients WHERE identifier_system = %s AND identifier_value = %s",
            system,
            value,
        )

    def get_encounter(self, encounter_id: UUID) -> dict | None:
        return self._one("SELECT resource FROM encounters WHERE id = %s", encounter_id)

    def encounters_for_patient(self, patient_id: UUID) -> list[dict]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT resource FROM encounters WHERE patient_id = %s ORDER BY updated_at",
                (patient_id,),
            ).fetchall()
        return [row["resource"] for row in rows]

    def dead_letters(self, status: str = "open", limit: int = 100) -> list[dict]:
        with self._connection() as conn:
            return conn.execute(
                _DEAD_LETTER_SELECT + " WHERE d.status = %s ORDER BY d.id LIMIT %s",
                (status, limit),
            ).fetchall()

    def dead_letter(self, dead_letter_id: int) -> dict | None:
        with self._connection() as conn:
            return conn.execute(
                _DEAD_LETTER_SELECT + " WHERE d.id = %s", (dead_letter_id,)
            ).fetchone()

    def _one(self, sql: str, *params: Any) -> dict | None:
        with self._connection() as conn:
            row = conn.execute(sql, params).fetchone()
        return row["resource"] if row else None


_DEAD_LETTER_SELECT = """
    SELECT d.id, d.status, d.created_at, d.resolved_at, d.resolved_message_id, d.issues,
           m.id AS message_id, m.sending_facility, m.control_id, m.event, m.ack_code, m.raw
    FROM dead_letters d JOIN messages m ON m.id = d.message_id
"""


class Transaction:
    def __init__(self, conn: Connection):
        self._conn = conn

    def savepoint(self):
        """A nested transaction: an exception inside rolls back only what happened inside."""
        return self._conn.transaction()

    def lock(self, *key: str) -> None:
        """Hold a lock on this key until the transaction ends."""
        self._conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("|".join(key),)
        )

    def processed_ack(self, sending_facility: str, control_id: str) -> str | None:
        """The ACK already sent for this message ID, if it was processed before."""
        row = self._conn.execute(
            "SELECT ack FROM messages WHERE sending_facility = %s AND control_id = %s"
            " AND status = 'processed'",
            (sending_facility, control_id),
        ).fetchone()
        return row["ack"] if row else None

    def insert_message(
        self,
        *,
        sending_facility: str,
        control_id: str | None,
        event: str | None,
        status: str,
        ack_code: str,
        ack: str,
        raw: str,
    ) -> int:
        row = self._conn.execute(
            "INSERT INTO messages (sending_facility, control_id, event, status, ack_code, ack, raw)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (sending_facility, control_id, event, status, ack_code, ack, raw),
        ).fetchone()
        return row["id"]

    def insert_dead_letter(self, message_id: int, issues: list[dict]) -> int:
        row = self._conn.execute(
            "INSERT INTO dead_letters (message_id, issues) VALUES (%s, %s) RETURNING id",
            (message_id, Jsonb(issues)),
        ).fetchone()
        return row["id"]

    def resolve_dead_letter(self, dead_letter_id: int, message_id: int) -> None:
        self._conn.execute(
            "UPDATE dead_letters SET status = 'resolved', resolved_at = now(),"
            " resolved_message_id = %s WHERE id = %s",
            (message_id, dead_letter_id),
        )

    def patient(self, system: str, value: str) -> StoredResource | None:
        row = self._conn.execute(
            "SELECT id, resource, version, last_event_at FROM patients"
            " WHERE identifier_system = %s AND identifier_value = %s",
            (system, value),
        ).fetchone()
        return StoredResource(**row) if row else None

    def encounter(self, system: str, value: str) -> StoredResource | None:
        row = self._conn.execute(
            "SELECT id, resource, version, last_event_at, patient_id FROM encounters"
            " WHERE identifier_system = %s AND identifier_value = %s",
            (system, value),
        ).fetchone()
        return StoredResource(**row) if row else None

    def save_patient(
        self, id: UUID, key: tuple[str, str], resource: dict, version: int, last_event_at: datetime
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO patients (id, identifier_system, identifier_value, resource, version,
                                  last_event_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (id) DO UPDATE SET resource = EXCLUDED.resource,
                version = EXCLUDED.version, last_event_at = EXCLUDED.last_event_at,
                updated_at = now()
            """,
            (id, *key, Jsonb(resource), version, last_event_at),
        )

    def save_encounter(
        self,
        id: UUID,
        key: tuple[str, str],
        patient_id: UUID,
        resource: dict,
        version: int,
        last_event_at: datetime,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO encounters (id, identifier_system, identifier_value, patient_id, resource,
                                    version, last_event_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (id) DO UPDATE SET resource = EXCLUDED.resource,
                version = EXCLUDED.version, last_event_at = EXCLUDED.last_event_at,
                updated_at = now()
            """,
            (id, *key, patient_id, Jsonb(resource), version, last_event_at),
        )

    def now(self) -> datetime:
        return self._conn.execute("SELECT now() AS now").fetchone()["now"]


def issues_to_json(issues) -> list[dict]:
    return [
        {"code": int(i.code), "severity": i.severity.value, "location": i.location, "text": i.text}
        for i in issues
    ]
