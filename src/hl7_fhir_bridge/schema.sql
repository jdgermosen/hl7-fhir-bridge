-- Applied at startup. Every statement is idempotent, so running it again changes nothing.

-- Every inbound message and the ACK it got: the audit trail, and how duplicates are detected.
CREATE TABLE IF NOT EXISTS messages (
    id               bigserial PRIMARY KEY,
    sending_facility text        NOT NULL DEFAULT '',   -- MSH-4
    control_id       text,                              -- MSH-10; NULL if the text did not parse
    event            text,                              -- MSH-9.2, e.g. A01
    received_at      timestamptz NOT NULL DEFAULT now(),
    status           text        NOT NULL CHECK (status IN ('processed', 'dead_letter')),
    ack_code         text        NOT NULL,
    ack              text        NOT NULL,
    raw              text        NOT NULL
);

-- A message ID may be processed successfully only once per sender. Failed attempts don't count,
-- so a corrected message can be resent with the same control ID.
CREATE UNIQUE INDEX IF NOT EXISTS messages_processed_once
    ON messages (sending_facility, control_id) WHERE status = 'processed';

CREATE TABLE IF NOT EXISTS patients (
    id               uuid PRIMARY KEY,
    identifier_system text       NOT NULL,
    identifier_value  text       NOT NULL,
    resource         jsonb       NOT NULL,              -- the FHIR Patient
    version          integer     NOT NULL,
    last_event_at    timestamptz NOT NULL,              -- time of the newest message applied
    updated_at       timestamptz NOT NULL,
    UNIQUE (identifier_system, identifier_value)
);

CREATE TABLE IF NOT EXISTS encounters (
    id               uuid PRIMARY KEY,
    identifier_system text       NOT NULL,
    identifier_value  text       NOT NULL,
    patient_id       uuid        NOT NULL REFERENCES patients (id),
    resource         jsonb       NOT NULL,              -- the FHIR Encounter
    version          integer     NOT NULL,
    last_event_at    timestamptz NOT NULL,
    updated_at       timestamptz NOT NULL,
    UNIQUE (identifier_system, identifier_value)
);
CREATE INDEX IF NOT EXISTS encounters_patient ON encounters (patient_id);

-- Messages that were not accepted (AE or AR), with the reasons, until someone resolves them.
CREATE TABLE IF NOT EXISTS dead_letters (
    id                  bigserial PRIMARY KEY,
    message_id          bigint      NOT NULL REFERENCES messages (id),
    issues              jsonb       NOT NULL,
    created_at          timestamptz NOT NULL DEFAULT now(),
    status              text        NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    resolved_at         timestamptz,
    resolved_message_id bigint REFERENCES messages (id)
);
CREATE INDEX IF NOT EXISTS dead_letters_open ON dead_letters (created_at) WHERE status = 'open';
