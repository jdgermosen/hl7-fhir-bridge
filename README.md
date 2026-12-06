# hl7-fhir-bridge

[![CI](https://github.com/jdgermosen/hl7-fhir-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/jdgermosen/hl7-fhir-bridge/actions/workflows/ci.yml)

A service that receives HL7 v2 ADT messages (admit, discharge, update), acknowledges them the way
hospital interfaces expect, converts them to FHIR R4 Patient and Encounter resources, and serves
those resources over a small FHIR-style API. Runs locally with Docker Compose and on AWS with
Lambda, API Gateway and Aurora Serverless v2.

All patient data in this repository is fictional.

## HL7 v2 and FHIR in three sentences

HL7 v2 is the pipe-delimited message format that hospital systems have exchanged since the 1990s:
when a patient is admitted, the registration system sends an `ADT^A01` message to every system
that needs to know. FHIR is the modern standard: data is modeled as JSON resources (Patient,
Encounter, ...) read and written over a REST API, which is what newer apps and patient-facing
tools use. Most hospitals run both, so a common integration job is translating v2 feeds into FHIR,
and that is what this service does.

## What it does

```mermaid
flowchart LR
    subgraph senders[Sending systems]
        EHR[EHR / registration]
    end
    EHR -- "HL7 v2 over MLLP (TCP)" --> MLLP[MLLP listener]
    EHR -- "HL7 v2 over HTTPS" --> API[HTTP API]
    MLLP --> P[Processor]
    API --> P
    P -- "parse, validate" --> ACK{{ACK: AA / AE / AR}}
    P -- "map to FHIR, merge" --> DB[(Postgres)]
    P -- "not accepted" --> DL[(Dead letters)]
    Client[FHIR client] -- "GET /fhir/Patient, /fhir/Encounter" --> API
    API --> DB
```

1. A message arrives over MLLP (the TCP framing hospital interface engines use) or HTTP.
2. It is parsed and validated. The sender gets an HL7 ACK: **AA** accepted, **AE** the content has
   an error (fix the data at the source), **AR** rejected (a message type this service doesn't
   handle; resending won't help). Problems are listed in `ERR` segments with HL7 table 0357 codes.
3. An accepted message is mapped to a FHIR Patient and Encounter and merged with what is stored.
4. Messages that are not accepted go to a dead-letter table with the reasons, where they can be
   listed, corrected and reprocessed.

Supported events: **A01** admit, **A03** discharge, **A08** update patient information.

## Quick start

Requires Docker and [uv](https://docs.astral.sh/uv/).

```sh
make up      # Postgres, the HTTP API on :8000 and the MLLP listener on :2575
make demo    # sends the sample messages over HTTP and MLLP, then lists the dead letters
make test    # lint and all tests
```

Then look at what was stored:

```sh
API_KEY=local-dev-key   # the local stack's key, from compose.yaml
curl -s -H "X-API-Key: $API_KEY" \
  'localhost:8000/fhir/Patient?identifier=urn:hl7-fhir-bridge:id:GENHOSP:MR|MRN100001'
```

Or open the interactive API docs at <http://localhost:8000/docs>: click **Authorize**, enter
`local-dev-key`, and paste a message from `samples/` into `POST /hl7`.

Without Docker, the offline commands still work:

```sh
uv run hl7-bridge ack samples/bad_missing_patient_id.hl7   # the ACK this message would get
uv run hl7-bridge fhir samples/adt_a01_admit.hl7           # the FHIR resources it maps to
```

[samples/](samples/README.md) has eight fictional messages, each built to test one case: clean
admit/update/discharge, a "messy" admit (several IDs, a maiden name, a birth year only, escaped
characters, an explicit null, no UTC offset, a custom Z-segment), and four that must fail.

## API

| Method and path | What it does |
|---|---|
| `POST /hl7` | Send one HL7 v2 message. The response body is the ACK. |
| `GET /fhir/Patient/{id}` | Read a Patient. |
| `GET /fhir/Patient?identifier=system\|value` | Find a Patient by identifier (FHIR search Bundle). |
| `GET /fhir/Encounter/{id}` | Read an Encounter. |
| `GET /fhir/Encounter?patient={id}` | A patient's Encounters (FHIR search Bundle). |
| `GET /dead-letters` | Messages that were not accepted, with the reasons. |
| `GET /dead-letters/{id}` | One of them, with the original message. |
| `POST /dead-letters/{id}/reprocess` | Process it again; the body can be a corrected message. |
| `GET /health` | Health check (no API key). |

Every endpoint except `/health` requires the `X-API-Key` header. Errors on FHIR endpoints are
FHIR `OperationOutcome` resources.

## Mapping

| HL7 v2 | FHIR R4 | Notes |
|---|---|---|
| PID-3 (repeats) | `Patient.identifier` | CX.4 assigning authority + CX.5 type → `system`. The MR (medical record number) identifier finds the stored patient. |
| PID-5 (repeats) | `Patient.name` | XPN.7 name type → `use` (L official, M maiden, D usual, N nickname). |
| PID-7 | `Patient.birthDate` | Precision kept: `1975` stays `1975`, never `1975-01-01`. |
| PID-8 | `Patient.gender` | M, F → male, female; O, A → other; U, N and unknown codes → unknown (with a warning in the ACK). |
| PID-11 (repeats) | `Patient.address` | Street, other designation → `line`; XAD.7 → `use`. |
| PID-13 (repeats) | `Patient.telecom` | Phone from country/area/local parts (or XTN.1 from older senders); NET → email. |
| PID-15 | `Patient.communication` | Language code → BCP 47. |
| PV1-19 | `Encounter.identifier` | The visit number ties an admit, its updates and its discharge together. Scoped by authority, or by the sending facility (MSH-4) if CX.4 is empty. |
| MSH-9.2 event | `Encounter.status` | A01 → in-progress, A03 → finished, A08 → unchanged. |
| PV1-2 | `Encounter.class` | I → IMP, E → EMER, O/R/C → AMB, P → PRENC (v3 ActCode). |
| PV1-3 | `Encounter.location` | Display only ("4W, room 401, bed A"); no Location resources. |
| PV1-7 | `Encounter.participant` | Attending doctor, type ATND. |
| PV1-10 | `Encounter.serviceType` | HL7 table 0069. |
| PV1-44, PV1-45 | `Encounter.period.start`, `.end` | Times without a UTC offset get the offset of the sending system's time zone on that date. |

Every resource the tests produce is validated with the
[fhir.resources](https://pypi.org/project/fhir.resources/) models (FHIR R4B, which has the same
Patient and Encounter as R4).

## Design decisions and trade-offs

**The ACK is sent only after the data is committed.** If the database is down, the service sends
no ACK at all (HTTP 503, or a closed MLLP connection), so the sender keeps the message and retries.
Answering AA first would tell the sender it can forget a message we might lose.

**Duplicates are answered, not reprocessed.** Senders retry after timeouts, so the same message
can arrive twice. A message ID (MSH-10) from a sending facility (MSH-4) is processed successfully
only once; a repeat gets the original ACK back and changes nothing. Failed attempts don't count,
so a corrected message can be resent with the same ID. Trade-off: a sender that reuses an ID for a
*different* message also gets the old ACK. IDs must be unique per sender, as the standard requires.

**Newer data wins, whatever the arrival order.** Each stored resource remembers the time of the
newest message applied (EVN-2, else MSH-7). An older message never overwrites or removes newer
data; it can only fill in what is missing, so a late A01 still supplies the admit time of an
encounter first seen through its A03. Encounter status only moves forward: a late admit cannot
reopen a finished encounter.

**Empty is not null.** In HL7 an empty field means "not sent, keep the stored value", while `""`
means "clear it". The mapping keeps the two apart, which matters for A08 updates that send only
some fields.

**Concurrency through advisory locks.** Two messages about the same patient can arrive at once
(two Lambda instances, two MLLP connections). Each transaction locks the message ID, then the
patient, then the encounter, always in that order, so they can't deadlock. A test sends the same
message from five threads at once and checks it is stored once.

**A visit number can't change owner.** If a message puts another patient on an existing visit,
it is answered AE (code 205) and goes to the dead letters. A savepoint rolls back the patient
changes made before the conflict was found.

**Identifier systems are keyed by authority and type.** A hospital's medical record number 1001
and its visit number 1001 are different identifiers. `IDENTIFIER_SYSTEMS` maps each pair to the
URI the organization registered; unmapped pairs get a placeholder URN.

**No patient data in logs.** Logs and metrics carry message IDs and outcomes only; API Gateway
access logs have no bodies; Postgres statement logging is off on purpose.

**My own parser instead of a library.** About 240 lines with comments, so every behavior is visible and tested:
delimiters read from MSH-2, split before unescaping, MSH field numbering, repetitions, escapes.

## AWS

```mermaid
flowchart LR
    Sender[Sender or FHIR client] -- HTTPS --> APIGW[API Gateway HTTP API<br/>throttled]
    APIGW --> L[Lambda<br/>Python 3.12, arm64]
    subgraph VPC[VPC, private subnets only: no internet gateway, no NAT]
        L --> A[(Aurora PostgreSQL<br/>Serverless v2, pauses at 0 ACU)]
        L --> VE[VPC endpoint]
    end
    VE --> SM[Secrets Manager<br/>DB password, API key]
    L -. logs and EMF metrics .-> CW[CloudWatch<br/>alarms → SNS]
```

- **Lambda behind API Gateway.** HTTP only on AWS: MLLP needs a long-lived TCP connection, which
  Lambda can't hold. A production MLLP endpoint would run on ECS behind a Network Load Balancer,
  or be handled by the hospital's interface engine forwarding over HTTPS.
- **Aurora Serverless v2 with a minimum of 0 ACU.** It pauses after 10 idle minutes, so an idle
  demo pays for storage only. The trade-off is the first request after a pause, which waits while
  the database resumes (AWS documents about 15 seconds). The function's 29-second timeout, just
  under API Gateway's 30-second limit, leaves room for that.
- **No internet access from the VPC.** The function reaches only the database and, through a VPC
  endpoint, Secrets Manager. The endpoint has a network interface in one Availability Zone to
  halve its cost, which a production setup would not do.
- **Secrets stay in Secrets Manager.** RDS creates and stores the database password itself; the
  API key is generated by Terraform. The function reads both at cold start; neither is in an
  environment variable.
- **Alarms** on function errors, API 5xx (senders not getting ACKs), and dead letters (a custom
  metric the app publishes in CloudWatch Embedded Metric Format).
- **Checks:** `terraform validate` and [Checkov](https://www.checkov.io/) run in CI. Every Checkov
  rule the stack doesn't meet is skipped in the code with the reason next to it.

### Estimated cost

Estimated from us-east-1 list prices (December 2026), not from a bill:

| Item | Idle, per month |
|---|---|
| Secrets Manager VPC endpoint, one AZ ($0.01/hour) | $7.30 |
| Two secrets ($0.40 each) | $0.80 |
| CloudWatch: three alarms, two custom metrics | about $0.90 |
| Aurora storage (well under 1 GB) | about $0.10 |
| Aurora compute while paused | $0 |
| **Total when idle** | **about $9** |

While in use, Aurora compute is $0.12 per ACU-hour (0.5 to 2 ACUs here). Lambda and API Gateway
stay within the free tier at demo volumes. `make destroy` removes all of it.

### Deploy

One-time setup, with administrator credentials:

```sh
terraform -chdir=infra/bootstrap init
terraform -chdir=infra/bootstrap apply    # set create_oidc_provider=false if the account has one
```

This creates the state bucket, the GitHub OIDC provider, and a deploy role that only GitHub
Actions jobs in this repository's `aws` environment can assume. Then either:

- **From GitHub Actions:** create a GitHub environment named `aws` (add yourself as a required
  reviewer), set the repository variables `AWS_DEPLOY_ROLE_ARN`, `TF_STATE_BUCKET` (both from the
  bootstrap output) and `AWS_REGION`, and run the **Deploy** workflow. It deploys and then sends a
  sample admit to the new API to check it. **Destroy** deletes the stack.
- **From your machine:** copy `infra/aws/backend.hcl.example` to `backend.hcl`, fill in the bucket,
  then `make init`, `make deploy`, `make smoke` and, when done, `make destroy`.

## Tests

```sh
make up && make test
```

- Unit tests: the parser, date handling, validation, ACKs, the FHIR mapping, the merge rules, the
  command-line tool and MLLP framing.
- Database tests against a real Postgres: the full admit → update → discharge flow, duplicates
  (including five simultaneous copies), out-of-order messages, a visit-number conflict, dead
  letters and reprocessing, and every API endpoint. They run in a separate `hl7bridge_test`
  database because they empty their tables.
- CI also builds the Lambda package and runs a secret scan (gitleaks) over the full history.

The Lambda package was also run in AWS's Lambda Python 3.12 arm64 image with its local runtime
emulator, against the Compose database, to check the handler, the API Gateway event format and
the compiled Postgres driver.

## Repository layout

```
src/hl7_fhir_bridge/
  hl7/          parser, date/time values, validation, ACKs
  fhir/         HL7 → FHIR mapping, merge rules, FHIR date/times
  processor.py  one message start to finish, in one transaction
  store.py      Postgres access (plain SQL) and locking
  schema.sql    tables, applied at startup
  api.py        HTTP API (FastAPI)
  mllp.py       MLLP listener and client
  aws_lambda.py Lambda entry point
  cli.py        hl7-bridge command
infra/bootstrap state bucket, GitHub OIDC, deploy role
infra/aws       the stack: network, database, Lambda, API Gateway, alarms
samples/        fictional messages
```

## What I'd do next

- **A least-privilege database user.** The app connects as the cluster's admin user. A migration
  step should create an application role with access to these four tables only.
- **Tighter deploy permissions.** The deploy role is limited to the services the stack uses and to
  its own IAM roles, but not to specific resources within EC2, RDS and Lambda.
- **More events:** A04 (register), A11/A12/A13 (cancel admit, transfer, discharge), and A40
  (patient merge), which needs linking and replacing Patient resources.
- **MLLP on AWS** with ECS Fargate behind a Network Load Balancer, sharing the processor.
- **Retention for raw messages.** The `messages` table keeps every original message for audit;
  with real data that needs a retention period and encryption with a customer-managed KMS key.
- **FHIR conformance:** a CapabilityStatement, `_history`, Location resources, and validation
  against a profile such as US Core.

## License

MIT
