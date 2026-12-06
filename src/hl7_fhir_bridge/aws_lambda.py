"""AWS Lambda entry point: API Gateway (HTTP API) -> Lambda -> this FastAPI app.

Secrets are read from Secrets Manager once per cold start, through a VPC endpoint, and kept in
memory. They are never put in environment variables, which anyone allowed to view the function's
configuration could read.

Environment variables (set by Terraform):
    DB_HOST, DB_NAME     the Aurora cluster endpoint and database name
    DB_SECRET_ARN        the RDS-managed secret holding the database username and password
    API_KEY_SECRET_ARN   the secret holding the API key

For running the handler locally in the Lambda emulator, DATABASE_URL and API_KEY are used instead
when they are set (see the README).
"""

from __future__ import annotations

import json
import os

from mangum import Mangum
from psycopg.conninfo import make_conninfo

from .api import FHIR_JSON, HL7_MEDIA_TYPE, create_app
from .config import Settings
from .store import Store


def _secret(arn: str) -> str:
    import boto3  # part of the Lambda runtime; not needed (or installed) for local use

    return boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"]


def _build_handler() -> Mangum:
    if "DATABASE_URL" in os.environ:  # local Lambda emulator only
        store = Store(os.environ["DATABASE_URL"], max_connections=1)
        app = create_app(store, Settings.from_env(), os.environ["API_KEY"])
        return _mangum(app)

    credentials = json.loads(_secret(os.environ["DB_SECRET_ARN"]))
    # make_conninfo quotes each value, so a password with spaces or quotes still works.
    conninfo = make_conninfo(
        host=os.environ["DB_HOST"],
        dbname=os.environ["DB_NAME"],
        user=credentials["username"],
        password=credentials["password"],
        sslmode="require",
        connect_timeout=30,  # a paused Aurora Serverless v2 database takes seconds to resume
    )
    # One request at a time per Lambda instance, so one connection is enough.
    store = Store(conninfo, max_connections=1)
    app = create_app(store, Settings.from_env(), _secret(os.environ["API_KEY_SECRET_ARN"]))
    return _mangum(app)


def _mangum(app) -> Mangum:
    # lifespan="off": the app needs no startup hook, and the store opens on first use.
    # Mangum base64-encodes response types it doesn't know as text; HL7 and FHIR JSON are text.
    return Mangum(
        app,
        lifespan="off",
        text_mime_types=["application/json", "text/", HL7_MEDIA_TYPE, FHIR_JSON],
    )


handler = _build_handler() if "AWS_LAMBDA_FUNCTION_NAME" in os.environ else None
