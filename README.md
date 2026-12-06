# hl7-fhir-bridge

A service that receives HL7 v2 ADT messages (admit, discharge, update), acknowledges them the way
hospital interfaces expect, and converts them to FHIR R4 Patient and Encounter resources.

All patient data in this repository is fictional.

## Status

Work in progress. Done so far: HL7 v2 parsing, validation of A01/A03/A08 messages, and ACK responses.

## Run it

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run pytest
uv run hl7-bridge ack samples/adt_a01_admit.hl7
```

`hl7-bridge ack` prints the ACK the service would send back. Try the files in
[samples/](samples/README.md): each one is a fictional message built to test one case.
