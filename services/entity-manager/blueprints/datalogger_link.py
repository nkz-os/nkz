"""Datalogger link routes that only the gateway may call (internal secret, no user session).

`POST /internal/datalogger-link/v1/pair` redeems a pairing code; it reads at most 4096 bytes of body (413 `too_large`). Nothing here reads
`Authorization`, cookies, `X-API-Key`, `X-Tenant-ID` or `Fiware-Service`: the tenant is the
one stored with the code. Every failure of a code answers `401 {"error": "pairing_failed"}`;
a database or broker failure answers 5xx and never that.

`PUT /internal/datalogger-link/v1/declaration` needs both gates, in this order: the internal secret
(`link_auth.require_gateway`), then the logger credential. The tenant and the datalogger are the
ones of the credential. A declaration writes admin metadata only, never the context broker.

`GET .../routing` and `POST .../applied` need the same two gates in the same order. The poll does a
bounded read (no build, no broker call); `applied` reads at most 65 536 bytes of body (413 beyond) and
stores only the wire fields of the report.
"""
import json
import logging
from functools import wraps

from flask import Blueprint, jsonify, request

import link_auth
import link_routing
import link_store
import link_wire
from dataloggers import ApiError

logger = logging.getLogger(__name__)

link_bp = Blueprint('datalogger_link', __name__)


@link_bp.after_request
def _not_storable(response):
    """Every answer of these routes may carry a credential or a password: nothing may keep it."""
    response.headers['Cache-Control'] = 'no-store'
    return response


def _guard(fn):
    """ApiError with its status and body; anything else a 500 that names no detail."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ApiError as e:
            return jsonify(e.body()), e.status
        except Exception as e:
            # Only the type: an error message may quote a statement parameter.
            logger.error("Error in %s: %s", fn.__name__, type(e).__name__)
            return jsonify({'error': 'Request failed'}), 500
    return wrapper


MAX_PAIR_BYTES = 4096


@link_bp.route('/internal/datalogger-link/v1/pair', methods=['POST'])
@_guard
def pair():
    link_auth.require_gateway()
    if request.content_length is not None and request.content_length > MAX_PAIR_BYTES:
        raise ApiError(413, 'too_large')
    raw = request.stream.read(MAX_PAIR_BYTES + 1)           # a missing or wrong Content-Length cannot get past this
    if len(raw) > MAX_PAIR_BYTES:
        raise ApiError(413, 'too_large')
    try:
        body = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise ApiError(401, 'pairing_failed')
    return jsonify(link_store.redeem_pairing_code(
        body.get('code'), body.get('installId'), body.get('mqttUsername'), body.get('software'))), 200


def _rejected(reason: str, status: int):
    return jsonify({'error': 'declaration_rejected', 'reason': reason}), status


def _read_declaration():
    """(document, size) of the request body, or (None, size) when it is not a JSON object.

    The size is the number of bytes actually read, capped one byte past the limit: a missing or
    wrong Content-Length never lets a larger body through.
    """
    raw = request.stream.read(link_wire.MAX_DECLARATION_BYTES + 1)
    try:
        doc = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        doc = None
    return doc, len(raw)


@link_bp.route('/internal/datalogger-link/v1/declaration', methods=['PUT'])
@_guard
def put_declaration():
    link_auth.require_gateway()
    identity = link_auth.resolve_credential(request.headers.get(link_auth.CREDENTIAL_HEADER))
    if identity is None:
        raise ApiError(401, 'unauthorized')
    if request.content_length is not None and request.content_length > link_wire.MAX_DECLARATION_BYTES:
        link_store.record_declaration_error(identity, 'too_large')
        return _rejected('too_large', 413)
    doc, size = _read_declaration()
    try:
        digest = link_store.save_declaration(identity, doc, size)
    except link_wire.WireError as exc:
        return _rejected(exc.reason, 413 if exc.reason == 'too_large' else 422)
    return jsonify({'hash': digest}), 200


def _identity():
    """Both gates, in order: the internal secret (503 if it fails), then the logger credential (401)."""
    link_auth.require_gateway()
    identity = link_auth.resolve_credential(request.headers.get(link_auth.CREDENTIAL_HEADER))
    if identity is None:
        raise ApiError(401, 'unauthorized')
    return identity


def _whole_number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@link_bp.route('/internal/datalogger-link/v1/routing', methods=['GET'])
@_guard
def get_routing():
    identity = _identity()
    return jsonify(link_store.routing_poll(
        identity, _whole_number(request.args.get('version')), request.args.get('hash'),
        request.args.get('declarationHash'))), 200


@link_bp.route('/internal/datalogger-link/v1/applied', methods=['POST'])
@_guard
def post_applied():
    identity = _identity()
    limit = link_routing.MAX_REPORT_BYTES
    if request.content_length is not None and request.content_length > limit:
        raise ApiError(413, 'report_too_large')
    raw = request.stream.read(limit + 1)
    if len(raw) > limit:
        raise ApiError(413, 'report_too_large')
    try:
        report = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ApiError(400, 'invalid_report') from None
    link_store.record_applied(identity, report)
    return '', 204
