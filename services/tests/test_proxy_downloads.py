"""A module's file download (PDF, spreadsheet, CSV) passes the gateway as an attachment the browser never renders;
anything else that is not JSON, above all HTML, is still refused (CodeQL py/reflective-xss)."""
from __future__ import annotations

import importlib.util
import os

import pytest
from flask import Flask

_path = os.path.join(os.path.dirname(__file__), "..", "common", "proxy_helpers.py")
_spec = importlib.util.spec_from_file_location("proxy_helpers", _path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
safe_json_proxy_response = _mod.safe_json_proxy_response

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class Upstream:
    def __init__(self, content_type, body=b"PK\x03\x04data", status=200, headers=None):
        self.headers = {"Content-Type": content_type, **(headers or {})}
        self.content, self.status_code = body, status


@pytest.fixture
def app():
    return Flask(__name__)


def _resp(app, upstream, extra=None):
    with app.test_request_context():
        r = safe_json_proxy_response(upstream, extra)
        return r if not isinstance(r, tuple) else app.make_response(r)


@pytest.mark.parametrize("ctype,ext", [("application/pdf", "pdf"), (XLSX, "xlsx"), ("text/csv; charset=utf-8", "csv")])
def test_a_module_file_download_passes_as_an_attachment(app, ctype, ext):
    up = Upstream(ctype, headers={"Content-Disposition": f'attachment; filename="cuaderno-cue-2026.{ext}"',
                                  "Set-Cookie": "x=1", "Content-Security-Policy": "none"})
    r = _resp(app, up, {"Access-Control-Allow-Origin": "https://app.example.test"})
    assert r.status_code == 200 and r.get_data() == b"PK\x03\x04data"
    assert r.headers["Content-Type"].split(";")[0] == ctype.split(";")[0]
    assert r.headers["Content-Disposition"] == f'attachment; filename="cuaderno-cue-2026.{ext}"'
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Access-Control-Allow-Origin"] == "https://app.example.test"
    assert "Set-Cookie" not in r.headers


@pytest.mark.parametrize("disposition", [None, 'inline; filename="x.pdf"', "inline", ""])
def test_a_download_is_always_an_attachment_never_shown_inline(app, disposition):
    up = Upstream("application/pdf", headers={"Content-Disposition": disposition} if disposition is not None else {})
    r = _resp(app, up)
    assert r.status_code == 200 and r.headers["Content-Disposition"].startswith("attachment")


@pytest.mark.parametrize("ctype", ["text/html; charset=utf-8", "image/svg+xml", "application/xhtml+xml",
                                   "text/plain", "application/octet-stream", "", "application/pdfx"])
def test_anything_else_not_json_is_still_refused(app, ctype):
    # Negative control: the XSS guard stays for HTML and every type not listed.
    r = _resp(app, Upstream(ctype, body=b"<script>alert(1)</script>"))
    assert r.status_code == 502
    assert r.get_json() == {"error": "Upstream returned non-JSON response"}


def test_a_header_injected_filename_never_reaches_the_browser(app):
    up = Upstream("application/pdf", headers={"Content-Disposition": 'attachment; filename="a.pdf"\r\nX-Evil: 1'})
    r = _resp(app, up)
    assert "\n" not in r.headers["Content-Disposition"] and "X-Evil" not in r.headers


def test_json_is_unchanged(app):
    r = _resp(app, Upstream("application/json", body=b'{"ok": true}'))
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert "Content-Disposition" not in r.headers


def test_an_other_case_pdf_with_html_inside_is_only_ever_an_attachment(app):
    r = _resp(app, Upstream("Application/PDF", body=b"<html><script>alert(1)</script></html>"))
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "application/pdf"
    assert r.headers["Content-Disposition"].startswith("attachment")
    assert r.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("status", [400, 404, 500, 503])
def test_an_error_that_is_not_json_is_still_refused_even_as_a_listed_type(app, status):
    r = _resp(app, Upstream("application/pdf", status=status))
    assert r.status_code == 502 and r.get_json() == {"error": "Upstream returned non-JSON response"}


def test_an_oversized_file_is_refused(app, monkeypatch):
    monkeypatch.setattr(_mod, "MAX_DOWNLOAD_BYTES", 10)
    r = _resp(app, Upstream("application/pdf", body=b"x" * 11))
    assert r.status_code == 502 and r.get_json() == {"error": "Upstream file too large"}
    # Control: at the limit it passes.
    r = _resp(app, Upstream("application/pdf", body=b"x" * 10))
    assert r.status_code == 200


@pytest.mark.parametrize("disposition,name", [
    ('attachment; filename="cuaderno-cue-2026.pdf"', "cuaderno-cue-2026.pdf"),
    ('attachment; filename="../etc/passwd"', "download.pdf"),
    ('attachment; filename="a b.pdf"', "download.pdf"),
    ('attachment; filename=""', "download.pdf"),
    ("attachment; filename*=UTF-8''x.pdf", "download.pdf"),
    ('attachment; filename="report.html"', "download.pdf"),
    ('attachment; filename="report.hta"', "download.pdf"),
    ('attachment; filename="REPORT.PDF"', "REPORT.PDF"),
    ('attachment; filename="a.pdf\nX: 1"', "download.pdf"),
])
def test_only_a_plain_filename_is_kept(app, disposition, name):
    r = _resp(app, Upstream("application/pdf", headers={"Content-Disposition": disposition}))
    assert r.headers["Content-Disposition"] == f'attachment; filename="{name}"'


@pytest.mark.parametrize("ctype", ["application/pdf, text/html", "text/html, application/pdf"])
def test_a_multi_valued_content_type_is_refused(app, ctype):
    assert _resp(app, Upstream(ctype)).status_code == 502


@pytest.mark.parametrize("status", [301, 302, 304])
def test_a_redirect_with_a_listed_type_is_still_refused(app, status):
    assert _resp(app, Upstream("application/pdf", status=status)).status_code == 502


def test_upstream_headers_never_ride_along_with_a_download(app):
    up = Upstream("  text/csv ; charset=utf-8", headers={
        "Set-Cookie": "s=1", "Content-Encoding": "gzip", "Cache-Control": "public, max-age=3600", "X-Upstream": "1"})
    r = _resp(app, up, {"Access-Control-Allow-Origin": "https://app.example.test"})
    assert r.status_code == 200 and r.headers["Content-Type"].startswith("text/csv")
    for h in ("Set-Cookie", "Content-Encoding", "X-Upstream"):
        assert h not in r.headers
    assert r.headers["Cache-Control"] == "no-store"
    assert r.headers["Access-Control-Allow-Origin"] == "https://app.example.test"
