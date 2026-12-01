import json
from pathlib import Path
from urllib.parse import parse_qs

from page import render
from repository import Notes


def application(database: Path):
    notes = Notes(database)

    def respond(environ, start_response):
        route = (environ["REQUEST_METHOD"], environ["PATH_INFO"])
        html = [("Content-Type", "text/html; charset=utf-8")]
        json_type = [("Content-Type", "application/json")]
        if route == ("GET", "/"):
            start_response("200 OK", html)
            return [render(notes.titles()).encode()]
        if route == ("GET", "/api/notes"):
            start_response("200 OK", json_type)
            return [json.dumps(notes.titles()).encode()]
        if route == ("POST", "/api/notes"):
            size = int(environ.get("CONTENT_LENGTH") or 0)
            fields = parse_qs(environ["wsgi.input"].read(size).decode())
            title = fields.get("title", [""])[0].strip()
            if not title:
                start_response("400 Bad Request", json_type)
                return [b'{"error": "title required"}']
            notes.add(title)
            start_response("303 See Other", [*html, ("Location", "/")])
            return [b""]
        start_response("404 Not Found", json_type)
        return [b'{"error": "not found"}']

    return respond
