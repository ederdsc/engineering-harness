import subprocess
import sys
from pathlib import Path

from inventory.storage import initialize
from test_reservations import persisted


def test_rejected_quantity_leaves_stock_and_ledger_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    initialize(path, 7)
    result = subprocess.run(
        [sys.executable, "-m", "inventory", str(path), "request", "-1"],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 2 and result.stdout == ""
    assert persisted(path) == (7, [])
