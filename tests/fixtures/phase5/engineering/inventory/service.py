import sqlite3
from contextlib import closing
from pathlib import Path

from .policy import remaining


def reserve(path: Path, reference: str, quantity: int) -> int:
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        existing = database.execute(
            "SELECT quantity, remaining FROM reservations WHERE reference = ?",
            (reference,),
        ).fetchone()
        if existing is not None:
            if quantity != existing[0]:
                raise ValueError(
                    "Reservation reference reused with a different quantity"
                )
            return int(existing[1])

        stock = database.execute("SELECT available FROM stock").fetchone()
        left = remaining(int(stock[0]), quantity)
        database.execute("UPDATE stock SET available = ?", (left,))
        database.execute(
            "INSERT INTO reservations VALUES (?, ?, ?)", (reference, quantity, left)
        )
        return left
