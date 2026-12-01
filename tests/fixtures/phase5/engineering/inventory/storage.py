import sqlite3
from contextlib import closing
from pathlib import Path


def initialize(path: Path, available: int) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "CREATE TABLE stock (available INTEGER NOT NULL CHECK (available >= 0))"
        )
        connection.execute("INSERT INTO stock VALUES (?)", (available,))
        connection.execute(
            """CREATE TABLE reservations (
                reference TEXT PRIMARY KEY,
                quantity INTEGER NOT NULL,
                remaining INTEGER NOT NULL
            )"""
        )
