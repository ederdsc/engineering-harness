import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from inventory.service import reserve
from inventory.storage import initialize


def persisted(path: Path) -> tuple[int, list[tuple[str, int, int]]]:
    with closing(sqlite3.connect(path)) as connection:
        (available,) = connection.execute("SELECT available FROM stock").fetchone()
        reservations = connection.execute(
            "SELECT reference, quantity, remaining FROM reservations ORDER BY reference"
        ).fetchall()
    return available, reservations


def test_reservation_replay_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    initialize(path, 8)

    assert reserve(path, "a", 3) == 5
    assert reserve(path, "b", 2) == 3
    assert reserve(path, "a", 3) == 5
    with pytest.raises(ValueError, match="different quantity"):
        reserve(path, "a", 1)
    assert persisted(path) == (3, [("a", 3, 5), ("b", 2, 3)])


def test_failed_ledger_write_rolls_back_stock(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    initialize(path, 8)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            """CREATE TRIGGER fail_ledger BEFORE INSERT ON reservations
               BEGIN SELECT RAISE(ABORT, 'ledger unavailable'); END"""
        )

    with pytest.raises(sqlite3.IntegrityError, match="ledger unavailable"):
        reserve(path, "a", 3)
    assert persisted(path) == (8, [])

    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("DROP TRIGGER fail_ledger")
    assert reserve(path, "a", 3) == 5
    assert persisted(path) == (5, [("a", 3, 5)])
