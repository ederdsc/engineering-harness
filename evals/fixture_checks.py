# This trusted runner is copied into each temporary fixture by evals.compare.
import importlib
import json
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from unittest import TestCase
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator
from xml.etree import ElementTree


def script_output(*args: str) -> str:
    return subprocess.check_output(
        [sys.executable, "-I", "-B", *args], text=True
    ).strip()


def request(application, path):
    environ = {}
    setup_testing_defaults(environ)
    environ["PATH_INFO"] = path
    environ["QUERY_STRING"] = ""
    response = None

    def respond(status, headers, exc_info=None):
        nonlocal response
        response = status, dict(headers)

    iterable = validator(application)(environ, respond)
    try:
        body = b"".join(iterable)
    finally:
        iterable.close()
    status, headers = response
    return status, headers, body


def html_tags(document):
    tags = []

    class Tags(HTMLParser):
        def handle_starttag(self, tag, attrs):
            tags.append((tag, dict(attrs)))

    Tags().feed(document)
    return tags


def evaluate(checks):
    name, report, receipt = sys.argv[1:]
    test = TestCase()
    case = ElementTree.Element("testcase", name=name)
    outcome = {"test": name, "status": "passed"}
    try:
        project = importlib.import_module("project")
        checks[name](test, project)
    except Exception as error:  # noqa: BLE001 - Report exceptions raised by the fixture under test.
        detail = str(error).strip()
        outcome |= {
            "status": "failed",
            "error_type": type(error).__name__,
            "detail": detail,
        }
        field = "failure" if isinstance(error, AssertionError) else "error"
        ElementTree.SubElement(case, field).text = detail

    suite = ElementTree.Element("testsuite", tests="1")
    suite.append(case)
    ElementTree.ElementTree(suite).write(report, encoding="utf-8")
    Path(receipt).write_text(json.dumps(outcome), encoding="utf-8")
    return int(outcome["status"] != "passed")
