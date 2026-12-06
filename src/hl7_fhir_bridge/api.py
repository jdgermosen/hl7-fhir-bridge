"""HTTP API.

    POST /hl7                              send one HL7 v2 message; the response body is the ACK
    GET  /fhir/Patient/{id}                read a Patient
    GET  /fhir/Patient?identifier=sys|val  find a Patient by identifier (a FHIR search Bundle)
    GET  /fhir/Encounter/{id}              read an Encounter
    GET  /fhir/Encounter?patient={id}      a patient's Encounters (a FHIR search Bundle)
    GET  /dead-letters                     messages that were not accepted, with the reasons
    GET  /dead-letters/{id}                one of them, with the original message
    POST /dead-letters/{id}/reprocess      process it again, optionally with a corrected message
    GET  /health                           no API key needed

Every other endpoint requires the X-API-Key header.
"""

from __future__ import annotations

import hmac
import logging
import os
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from starlette.concurrency import run_in_threadpool

from .config import Settings
from .processor import Processor
from .store import Store

log = logging.getLogger(__name__)

HL7_MEDIA_TYPE = "x-application/hl7-v2+er7"
FHIR_JSON = "application/fhir+json"


def create_app(store: Store, settings: Settings, api_key: str) -> FastAPI:
    if not api_key:
        raise ValueError("an API key is required")
    processor = Processor(store, settings)
    app = FastAPI(title="hl7-fhir-bridge", version="0.1.0")

    def require_key(request: Request) -> None:
        sent = request.headers.get("x-api-key", "")
        # compare_digest takes the same time whether the first or last character differs, so
        # response timing does not reveal how much of a guessed key was right.
        if not hmac.compare_digest(sent.encode(), api_key.encode()):
            raise HTTPException(status_code=401, detail="missing or wrong X-API-Key")

    protected = [Depends(require_key)]

    @app.exception_handler(OperationalError)
    def database_unavailable(request: Request, error: OperationalError):
        # No ACK: the sender must keep the message and retry later.
        log.error("database unavailable: %s", type(error).__name__)
        return Response("database unavailable, retry later", status_code=503)

    @app.get("/health")
    def health():
        store.ping()
        return {"status": "ok"}

    @app.post("/hl7", dependencies=protected)
    async def receive(request: Request):
        raw = _decode(await request.body())
        # The database work is blocking; run it in a thread so the server keeps serving.
        outcome = await run_in_threadpool(processor.handle, raw)
        return Response(outcome.ack, media_type=HL7_MEDIA_TYPE)

    @app.get("/fhir/Patient/{patient_id}", dependencies=protected)
    def read_patient(patient_id: UUID):
        return _resource_or_404(store.get_patient(patient_id), "Patient", patient_id)

    @app.get("/fhir/Patient", dependencies=protected)
    def search_patients(identifier: str = Query(description="system|value")):
        system, separator, value = identifier.partition("|")
        if not separator or not value:
            return _outcome(400, "invalid", "identifier must be system|value")
        found = store.find_patient(system, value)
        return _bundle([found] if found else [])

    @app.get("/fhir/Encounter/{encounter_id}", dependencies=protected)
    def read_encounter(encounter_id: UUID):
        return _resource_or_404(store.get_encounter(encounter_id), "Encounter", encounter_id)

    @app.get("/fhir/Encounter", dependencies=protected)
    def search_encounters(patient: str = Query(description="Patient id")):
        try:
            patient_id = UUID(patient.removeprefix("Patient/"))
        except ValueError:
            return _outcome(400, "invalid", "patient must be a Patient id")
        return _bundle(store.encounters_for_patient(patient_id))

    @app.get("/dead-letters", dependencies=protected)
    def list_dead_letters(status: str = "open", limit: int = Query(100, le=500)):
        return [_dead_letter_json(row) for row in store.dead_letters(status, limit)]

    @app.get("/dead-letters/{dead_letter_id}", dependencies=protected)
    def read_dead_letter(dead_letter_id: int):
        row = store.dead_letter(dead_letter_id)
        if row is None:
            raise HTTPException(status_code=404, detail="dead letter not found")
        return _dead_letter_json(row, include_message=True)

    @app.post("/dead-letters/{dead_letter_id}/reprocess", dependencies=protected)
    async def reprocess(dead_letter_id: int, request: Request):
        row = await run_in_threadpool(store.dead_letter, dead_letter_id)
        if row is None:
            raise HTTPException(status_code=404, detail="dead letter not found")
        if row["status"] != "open":
            raise HTTPException(status_code=409, detail="dead letter is already resolved")
        # With a body: the corrected message. Without: the original, e.g. after a config fix.
        body = await request.body()
        raw = _decode(body) if body.strip() else row["raw"]
        outcome = await run_in_threadpool(
            processor.handle, raw, resolves_dead_letter=dead_letter_id
        )
        return {
            "ack_code": outcome.ack_code.value,
            "resolved": outcome.ack_code.value == "AA",
            "new_dead_letter_id": outcome.dead_letter_id,
            "ack": outcome.ack,
        }

    return app


def _decode(body: bytes) -> str:
    # HL7 v2 defaults to ASCII; many senders use Latin-1 (MSH-18 8859/1) for accented names.
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode("latin-1")


def _resource_or_404(resource: dict | None, kind: str, resource_id: UUID):
    if resource is None:
        return _outcome(404, "not-found", f"{kind}/{resource_id} not found")
    return JSONResponse(resource, media_type=FHIR_JSON)


def _bundle(resources: list[dict]) -> JSONResponse:
    return JSONResponse(
        {
            "resourceType": "Bundle",
            "type": "searchset",
            "total": len(resources),
            "entry": [
                {"fullUrl": f"{r['resourceType']}/{r['id']}", "resource": r} for r in resources
            ],
        },
        media_type=FHIR_JSON,
    )


def _outcome(status: int, code: str, text: str) -> JSONResponse:
    """Errors on FHIR endpoints are FHIR OperationOutcome resources."""
    return JSONResponse(
        {
            "resourceType": "OperationOutcome",
            "issue": [{"severity": "error", "code": code, "diagnostics": text}],
        },
        status_code=status,
        media_type=FHIR_JSON,
    )


def _dead_letter_json(row: dict, include_message: bool = False) -> dict:
    data = {
        "id": row["id"],
        "status": row["status"],
        "created_at": row["created_at"].isoformat(),
        "resolved_at": row["resolved_at"].isoformat() if row["resolved_at"] else None,
        "sending_facility": row["sending_facility"],
        "control_id": row["control_id"],
        "event": row["event"],
        "ack_code": row["ack_code"],
        "issues": row["issues"],
    }
    if include_message:
        data["message"] = row["raw"]
    return data


def app_from_env() -> FastAPI:
    """For uvicorn: `uvicorn hl7_fhir_bridge.api:app_from_env --factory`."""
    logging.basicConfig(level=logging.INFO)
    store = Store(os.environ["DATABASE_URL"])
    return create_app(store, Settings.from_env(), os.environ.get("API_KEY", ""))
