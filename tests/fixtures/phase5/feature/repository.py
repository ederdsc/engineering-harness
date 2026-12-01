import sqlite3
from contextlib import closing
from pathlib import Path


class Notes:
    def __init__(self, database: Path) -> None:
        self.database = database
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, title TEXT NOT NULL)"
            )

    def add(self, title: str) -> None:
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("INSERT INTO notes (title) VALUES (?)", (title,))

    def titles(self) -> list[str]:
        with closing(sqlite3.connect(self.database)) as connection:
            return [
                title
                for (title,) in connection.execute(
                    "SELECT title FROM notes ORDER BY id"
                )
            ]
