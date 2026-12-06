"""Command-line tools.

    hl7-bridge ack samples/adt_a01_admit.hl7

prints the ACK the service would send back for that message. The exit code is 0 for AA,
1 for AE and 2 for AR, so it can be used in scripts.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .hl7.ack import acknowledge
from .hl7.validate import AckCode

EXIT_CODES = {AckCode.ACCEPT: 0, AckCode.ERROR: 1, AckCode.REJECT: 2}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hl7-bridge")
    commands = parser.add_subparsers(dest="command", required=True)
    ack_command = commands.add_parser("ack", help="print the ACK for an HL7 message file")
    ack_command.add_argument("file", type=Path, help="HL7 v2 message file ('-' for stdin)")
    args = parser.parse_args(argv)

    if str(args.file) == "-":
        raw = sys.stdin.read()
    else:
        # Read bytes, not text: text mode would turn the \r segment separators into \n.
        raw = args.file.read_bytes().decode()
    ack = acknowledge(raw)
    # Segments end in \r, which a terminal would draw over each other; show one per line.
    print(ack.text.rstrip("\r").replace("\r", "\n"))
    return EXIT_CODES[ack.result.ack_code]


if __name__ == "__main__":
    sys.exit(main())
