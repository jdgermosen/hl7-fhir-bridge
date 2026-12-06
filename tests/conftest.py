import os
from pathlib import Path

import pytest

from hl7_fhir_bridge.config import Settings
from hl7_fhir_bridge.store import Store

SAMPLES = Path(__file__).parent.parent / "samples"
SETTINGS = Settings(identifier_systems={"GENHOSP^MR": "http://genhosp.example.org/mrn"})


def sample(name: str) -> str:
    return (SAMPLES / f"{name}.hl7").read_bytes().decode()


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("set DATABASE_URL to run the database tests (docker compose up db)")
    return url


@pytest.fixture
def store(database_url):
    store = Store(database_url)
    store.ping()  # creates the tables on first use
    with store.transaction() as tx:
        tx._conn.execute("TRUNCATE dead_letters, messages, encounters, patients CASCADE")
    yield store
    store.close()
