"""Safe upstream proxy responses — CodeQL reflected XSS (A5)."""

from __future__ import annotations

import re
from typing import Any

from flask import Response, jsonify, make_response

_JSON_PREFIXES = ("application/json", "application/ld+json", "application/problem+json")


def _is_json_content_type(content_type: str) -> bool:
    base = (content_type or "").split(";", 1)[0].strip().lower()
    if not base:
        return False
    if base in _JSON_PREFIXES:
        return True
    return base.endswith("+json")


# Files a module may hand to the browser through the gateway (a campaign notebook, a register export). Never HTML,
# SVG or anything a browser renders: those stay refused like any other non-JSON body.
_DOWNLOAD_TYPES = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "text/csv": "csv",
}
# A notebook or an export of a large farm is a few MB; 25 MB bounds what one response may push through the gateway.
# The upstream body is already read by the caller (requests without stream): this cap limits what is forwarded,
# not what was read.
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
_SAFE_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_FILENAME_IN_DISPOSITION = re.compile(r'filename="([^"]*)"')


def _download_disposition(upstream: str, extension: str) -> str:
    """Always ``attachment`` (never shown inline). The module's filename only when it is plain (letters, digits,
    dot, dash, underscore) and ends in the type's extension: anything else, a quote or CR/LF above all, gives a
    generic name."""
    found = _FILENAME_IN_DISPOSITION.search(upstream or "")
    name = found.group(1) if found else ""
    # The extension must be the type's: a .html or .hta under application/pdf would open as something else.
    if not _SAFE_FILENAME.fullmatch(name) or not name.lower().endswith(f".{extension}"):
        name = f"download.{extension}"
    return f'attachment; filename="{name}"'


def _download_response(resp: Any, base: str, extra_headers: dict[str, str] | None) -> Response:
    """A file a module returns (2xx, listed type): as an attachment the browser never sniffs or renders."""
    body = resp.content
    if len(body) > MAX_DOWNLOAD_BYTES:
        return jsonify({"error": "Upstream file too large"}), 502
    headers = {
        "Content-Type": base,
        "Content-Disposition": _download_disposition(resp.headers.get("Content-Disposition", ""),
                                                     _DOWNLOAD_TYPES[base]),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    if extra_headers:
        headers.update(extra_headers)
    return make_response(body, resp.status_code, headers)


def safe_json_proxy_response(
    resp: Any,
    extra_headers: dict[str, str] | None = None,
) -> Response:
    """Return upstream body only when Content-Type is JSON; strip hop-by-hop headers."""
    content_type = resp.headers.get("Content-Type", "")
    if not _is_json_content_type(content_type):
        base = content_type.split(";", 1)[0].strip().lower()
        if base in _DOWNLOAD_TYPES and 200 <= resp.status_code < 300:
            return _download_response(resp, base, extra_headers)
        return jsonify({"error": "Upstream returned non-JSON response"}), 502

    out_headers: dict[str, str] = {}
    for key, value in resp.headers.items():
        lower = key.lower()
        if lower in {
            "content-encoding",
            "transfer-encoding",
            "set-cookie",
            "content-security-policy",
            "content-length",
        }:
            continue
        out_headers[key] = value
    out_headers["Content-Type"] = content_type.split(";", 1)[0].strip()
    if extra_headers:
        out_headers.update(extra_headers)

    return make_response(resp.content, resp.status_code, out_headers)
