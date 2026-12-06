"""Command-line tools.

hl7-bridge ack samples/adt_a01_admit.hl7     print the ACK for a message (exit 0 AA, 1 AE, 2 AR)
hl7-bridge fhir samples/adt_a01_admit.hl7    print the FHIR Patient and Encounter it maps to
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Settings
from .fhir.mapping import map_encounter, map_patient
from .fhir.merge import merge_encounter, merge_patient
from .hl7.ack import acknowledge
from .hl7.validate import AckCode

EXIT_CODES = {AckCode.ACCEPT: 0, AckCode.ERROR: 1, AckCode.REJECT: 2}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hl7-bridge")
    commands = parser.add_subparsers(dest="command", required=True)
    ack_command = commands.add_parser("ack", help="print the ACK for an HL7 message file")
    ack_command.add_argument("file", type=Path, help="HL7 v2 message file ('-' for stdin)")
    fhir_command = commands.add_parser("fhir", help="print the FHIR resources for a message file")
    fhir_command.add_argument("file", type=Path, help="HL7 v2 message file ('-' for stdin)")
    args = parser.parse_args(argv)

    raw = _read(args.file)
    ack = acknowledge(raw)
    if args.command == "fhir":
        return _print_fhir(ack)
    # Segments end in \r, which a terminal would draw over each other; show one per line.
    print(ack.text.rstrip("\r").replace("\r", "\n"))
    return EXIT_CODES[ack.result.ack_code]


def _read(path: Path) -> str:
    if str(path) == "-":
        return sys.stdin.read()
    # Read bytes, not text: text mode would turn the \r segment separators into \n.
    return path.read_bytes().decode()


def _print_fhir(ack) -> int:
    if not ack.result.accepted:
        print(ack.text.rstrip("\r").replace("\r", "\n"), file=sys.stderr)
        return EXIT_CODES[ack.result.ack_code]
    settings = Settings.from_env()
    # As if nothing were stored yet; the service gives stored resources real IDs.
    patient = merge_patient(None, map_patient(ack.message, settings), newer=True)
    encounter = merge_encounter(None, map_encounter(ack.message, settings), "new", newer=True)
    print(json.dumps([patient, encounter], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
