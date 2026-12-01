import json
from pathlib import Path

from api import application
from client import request


def test_api_validates_and_persists_notes(tmp_path: Path) -> None:
    database = tmp_path / "notes.sqlite3"
    app = application(database)

    status, headers, content = request(app, "POST", "/api/notes", title="  ")
    assert status == 400
    assert headers["Content-Type"] == "application/json"
    assert json.loads(content) == {"error": "title required"}

    status, headers, _ = request(app, "POST", "/api/notes", title=" Revisar contrato ")
    assert status == 303 and headers["Location"] == "/"
    status, headers, content = request(application(database), "GET", "/api/notes")
    assert status == 200 and headers["Content-Type"] == "application/json"
    assert json.loads(content) == ["Revisar contrato"]
    assert (
        json.loads(
            request(application(tmp_path / "other.sqlite3"), "GET", "/api/notes")[2]
        )
        == []
    )
