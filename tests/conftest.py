import os
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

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
        pytest.skip("set DATABASE_URL to run the database tests (make up)")
    _create_database_if_missing(url)
    return url


def _create_database_if_missing(url: str) -> None:
    """Tests empty their tables, so they use their own database, e.g. hl7bridge_test,
    never the one the local stack uses."""
    params = conninfo_to_dict(url)
    name = params["dbname"]
    with psycopg.connect(make_conninfo(url, dbname="postgres"), autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture
def store(database_url):
    store = Store(database_url)
    store.ping()  # creates the tables on first use
    with store.transaction() as tx:
        tx._conn.execute("TRUNCATE dead_letters, messages, encounters, patients CASCADE")
    yield store
    store.close()
