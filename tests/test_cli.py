from pathlib import Path

import pytest

from hl7_fhir_bridge.cli import main

SAMPLES = Path(__file__).parent.parent / "samples"


@pytest.mark.parametrize(
    "sample, exit_code, msa",
    [
        ("adt_a01_admit", 0, "MSA|AA|MSG00001"),
        ("bad_missing_patient_id", 1, "MSA|AE|MSG00005"),
        ("bad_unsupported_order", 2, "MSA|AR|MSG00008"),
    ],
)
def test_ack_command(sample, exit_code, msa, capsys):
    assert main(["ack", str(SAMPLES / f"{sample}.hl7")]) == exit_code
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("MSH|")
    assert lines[1] == msa
