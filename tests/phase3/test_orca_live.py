"""Optional, read-only smoke against an explicitly authorized existing checkout."""

import json
import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.orca_live
def test_orca_inspects_authorized_checkout_without_mutation(harness_bin: str) -> None:
    location = os.environ.get("HARNESS_ORCA_SMOKE_PROJECT")
    if location is None:
        pytest.skip("Defina HARNESS_ORCA_SMOKE_PROJECT para um checkout autorizado.")
    project = Path(location).resolve(strict=True)

    def invoke(*args: str) -> dict:
        result = subprocess.run(
            [harness_bin, "--project", str(project), "orca", *args, "--json"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert result.returncode == 0, (args, result.stdout, result.stderr)
        return json.loads(result.stdout)

    assert invoke("probe")["ready"]
    discovery = invoke("discover")
    assert discovery["project"]["path"] == str(project)
    assert discovery["project"]["kind"] == "git"
