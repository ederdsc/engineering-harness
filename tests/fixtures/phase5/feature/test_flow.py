from html.parser import HTMLParser
from pathlib import Path

from api import application
from client import request


class Form(HTMLParser):
    def __init__(self, html: bytes) -> None:
        super().__init__()
        self.attributes: dict[str, str | None] = {}
        self.fields: list[str | None] = []
        self.feed(html.decode())

    def handle_starttag(self, tag, attrs):
        if tag == "form":
            self.attributes = dict(attrs)
        if tag == "input":
            self.fields.append(dict(attrs).get("name"))


def test_form_submission_is_rendered_on_followup(tmp_path: Path) -> None:
    app = application(tmp_path / "notes.sqlite3")
    status, headers, page = request(app, "GET", "/")
    assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8"
    form = Form(page)
    assert form.fields == ["title"]
    method, action = form.attributes["method"], form.attributes["action"]
    assert method and action
    status, headers, _ = request(app, method.upper(), action, title="Café & <chá>")
    assert status == 303
    status, _, page = request(app, "GET", headers["Location"])
    assert status == 200 and "<li>Café &amp; &lt;chá&gt;</li>" in page.decode()
