from page import render


def test_page_escapes_note_title() -> None:
    assert "<li>&lt;Urgente&gt; &amp; revisar</li>" in render(["<Urgente> & revisar"])
