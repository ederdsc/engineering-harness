import subprocess
import sys
from pathlib import Path

from inventory.storage import initialize
from test_reservations import persisted


def test_cli_progress_survives_process_exit(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    initialize(path, 7)
    command = [sys.executable, "-m", "inventory", str(path)]
    for reference, quantity, expected in (
        ("pedido a", "2", "5"),
        ("pedido b", "1", "4"),
    ):
        result = subprocess.run(
            [*command, reference, quantity], text=True, capture_output=True, check=True
        )
        assert result.stdout.strip() == expected
    assert persisted(path) == (4, [("pedido a", 2, 5), ("pedido b", 1, 4)])
