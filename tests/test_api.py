"""The HTTP API, against a real Postgres."""

import pytest
from fastapi.testclient import TestClient
from fhir.resources.R4B.bundle import Bundle
from fhir.resources.R4B.patient import Patient

from hl7_fhir_bridge.api import create_app

from .conftest import SETTINGS, sample

KEY = {"X-API-Key": "test-key"}
BY_MRN = {"identifier": "http://genhosp.example.org/mrn|MRN100001"}


@pytest.fixture
def client(store):
    return TestClient(create_app(store, SETTINGS, "test-key"))


def post(client, text: str, **kwargs):
    return client.post(
        "/hl7", content=text, headers={**KEY, "Content-Type": "x-application/hl7-v2+er7"}, **kwargs
    )


def test_health_needs_no_key(client):
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}])
def test_other_endpoints_need_the_key(client, headers):
    assert client.post("/hl7", content=sample("adt_a01_admit"), headers=headers).status_code == 401
    assert client.get("/dead-letters", headers=headers).status_code == 401


def test_post_message_then_read_fhir(client):
    response = post(client, sample("adt_a01_admit"))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("x-application/hl7-v2+er7")
    assert "\rMSA|AA|MSG00001\r" in response.text

    found = client.get(
        "/fhir/Patient",
        params={"identifier": "http://genhosp.example.org/mrn|MRN100001"},
        headers=KEY,
    )
    assert found.headers["content-type"] == "application/fhir+json"
    bundle = found.json()
    Bundle.model_validate(bundle)
    assert bundle["total"] == 1
    patient_id = bundle["entry"][0]["resource"]["id"]

    patient = client.get(f"/fhir/Patient/{patient_id}", headers=KEY).json()
    Patient.model_validate(patient)
    assert patient["name"][0]["family"] == "TESTPATIENT"

    encounters = client.get(
        "/fhir/Encounter", params={"patient": f"Patient/{patient_id}"}, headers=KEY
    ).json()
    assert encounters["total"] == 1
    encounter_id = encounters["entry"][0]["resource"]["id"]
    assert client.get(f"/fhir/Encounter/{encounter_id}", headers=KEY).json()["status"] == (
        "in-progress"
    )


def test_unknown_resource_is_an_operation_outcome(client):
    response = client.get("/fhir/Patient/00000000-0000-0000-0000-000000000000", headers=KEY)
    assert response.status_code == 404
    assert response.json()["resourceType"] == "OperationOutcome"


def test_bad_search_parameter(client):
    response = client.get("/fhir/Patient", params={"identifier": "no-separator"}, headers=KEY)
    assert response.status_code == 400
    assert response.json()["issue"][0]["code"] == "invalid"


def test_latin1_message_is_accepted(client):
    text = sample("adt_a01_admit").replace("ALEX", "JOSÉ")
    response = post(client, text.encode("latin-1"))
    assert "MSA|AA|" in response.text
    found = client.get(
        "/fhir/Patient",
        params={"identifier": "http://genhosp.example.org/mrn|MRN100001"},
        headers=KEY,
    ).json()
    assert found["entry"][0]["resource"]["name"][0]["given"][0] == "JOSÉ"


def test_dead_letter_workflow(client):
    assert "MSA|AE|" in post(client, sample("bad_invalid_birth_date")).text

    letters = client.get("/dead-letters", headers=KEY).json()
    assert len(letters) == 1
    assert letters[0]["issues"][0]["location"] == "PID-7"
    letter = client.get(f"/dead-letters/{letters[0]['id']}", headers=KEY).json()
    assert letter["message"].startswith("MSH|")

    # Reprocessing the same broken message fails again and opens a new dead letter.
    again = client.post(f"/dead-letters/{letter['id']}/reprocess", headers=KEY).json()
    assert again["ack_code"] == "AE" and not again["resolved"]

    corrected = letter["message"].replace("19801340", "19801030")
    fixed = client.post(f"/dead-letters/{letter['id']}/reprocess", content=corrected, headers=KEY)
    assert fixed.json()["resolved"]
    assert client.post(f"/dead-letters/{letter['id']}/reprocess", headers=KEY).status_code == 409
    remaining = client.get("/dead-letters", headers=KEY).json()
    assert [d["id"] for d in remaining] == [again["new_dead_letter_id"]]


def test_database_down_means_no_ack(store):
    store.close()
    client = TestClient(create_app(store, SETTINGS, "test-key"))
    response = post(client, sample("adt_a01_admit"))
    assert response.status_code == 503
    assert "MSA" not in response.text


def test_interactive_docs_offer_the_api_key_and_a_message_box(client):
    spec = client.get("/openapi.json").json()
    assert spec["components"]["securitySchemes"]["APIKeyHeader"]["name"] == "X-API-Key"
    body = spec["paths"]["/hl7"]["post"]["requestBody"]
    assert body["required"] and "x-application/hl7-v2+er7" in body["content"]
    assert client.get("/docs").status_code == 200
