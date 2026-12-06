"""Command-line tools.

hl7-bridge ack FILE           print the ACK for a message, offline (exit 0 AA, 1 AE, 2 AR)
hl7-bridge fhir FILE          print the FHIR Patient and Encounter it maps to, offline
hl7-bridge send FILE... --to http://localhost:8000 --api-key KEY
hl7-bridge send FILE... --to mllp://localhost:2575
                              send messages to a running service, in order, and print each ACK
hl7-bridge serve-mllp         run the MLLP listener (needs DATABASE_URL)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from psycopg import OperationalError

from . import mllp
from .config import Settings
from .fhir.mapping import map_encounter, map_patient
from .fhir.merge import merge_encounter, merge_patient
from .hl7.ack import acknowledge
from .hl7.parser import decode
from .hl7.validate import AckCode

EXIT_CODES = {AckCode.ACCEPT: 0, AckCode.ERROR: 1, AckCode.REJECT: 2}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hl7-bridge")
    commands = parser.add_subparsers(dest="command", required=True)

    ack_command = commands.add_parser("ack", help="print the ACK for an HL7 message file")
    ack_command.add_argument("file", type=Path, help="HL7 v2 message file ('-' for stdin)")
    fhir_command = commands.add_parser("fhir", help="print the FHIR resources for a message file")
    fhir_command.add_argument("file", type=Path, help="HL7 v2 message file ('-' for stdin)")

    send_command = commands.add_parser("send", help="send message files to a running service")
    send_command.add_argument("files", type=Path, nargs="+")
    send_command.add_argument(
        "--to", required=True, help="http(s)://host[:port] or mllp://host:port"
    )
    send_command.add_argument("--api-key", default=os.environ.get("API_KEY", ""))

    serve_command = commands.add_parser("serve-mllp", help="run the MLLP listener")
    serve_command.add_argument("--host", default="0.0.0.0")
    serve_command.add_argument("--port", type=int, default=2575)

    args = parser.parse_args(argv)
    if args.command == "send":
        return _send(args.files, args.to, args.api_key)
    if args.command == "serve-mllp":
        return _serve_mllp(args.host, args.port)

    ack = acknowledge(_read(args.file))
    if args.command == "fhir":
        return _print_fhir(ack)
    print(_readable(ack.text))
    return EXIT_CODES[ack.result.ack_code]


def _read(path: Path) -> str:
    if str(path) == "-":
        return sys.stdin.read()
    # Read bytes, not text: text mode would turn the \r segment separators into \n.
    return decode(path.read_bytes())


def _readable(hl7: str) -> str:
    # Segments end in \r, which a terminal would draw over each other; show one per line.
    return hl7.rstrip("\r").replace("\r", "\n")


def _print_fhir(ack) -> int:
    if not ack.result.accepted:
        print(_readable(ack.text), file=sys.stderr)
        return EXIT_CODES[ack.result.ack_code]
    settings = Settings.from_env()
    # As if nothing were stored yet; the service gives stored resources real IDs.
    patient = merge_patient(None, map_patient(ack.message, settings), newer=True)
    encounter = merge_encounter(None, map_encounter(ack.message, settings), "new", newer=True)
    print(json.dumps([patient, encounter], indent=2))
    return 0


def _send(files: list[Path], to: str, api_key: str) -> int:
    target = urlparse(to)
    for path in files:
        text = _read(path)
        if target.scheme == "mllp":
            ack = mllp.send(target.hostname or "localhost", target.port or 2575, text)
        elif target.scheme in ("http", "https"):
            request = urllib.request.Request(
                to.rstrip("/") + "/hl7",
                data=text.encode(),
                headers={"Content-Type": "x-application/hl7-v2+er7", "X-API-Key": api_key},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=60) as response:
                ack = decode(response.read())
        else:
            print(f"unsupported target {to!r}: use http(s):// or mllp://", file=sys.stderr)
            return 2
        print(f"--- {path.name}\n{_readable(ack)}")
    return 0


def _serve_mllp(host: str, port: int) -> int:
    from .processor import Processor
    from .store import Store

    logging.basicConfig(level=logging.INFO)
    processor = Processor(Store(os.environ["DATABASE_URL"]), Settings.from_env())

    def handle(text: str) -> str | None:
        try:
            return processor.handle(text).ack
        except OperationalError:
            logging.exception("database unavailable; closing the connection without an ACK")
            return None

    async def run() -> None:
        server = await mllp.start_server(handle, host, port)
        logging.info("MLLP listening on %s:%s", host, port)
        async with server:
            await server.serve_forever()

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
