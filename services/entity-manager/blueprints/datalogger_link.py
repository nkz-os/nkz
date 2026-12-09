"""Datalogger link routes that only the gateway may call (internal secret, no user session).

`POST /internal/datalogger-link/v1/pair` redeems a pairing code. Nothing here reads
`Authorization`, cookies, `X-API-Key`, `X-Tenant-ID` or `Fiware-Service`: the tenant is the
one stored with the code. Every failure of a code answers `401 {"error": "pairing_failed"}`;
a database or broker failure answers 5xx and never that.

`PUT /internal/datalogger-link/v1/declaration` needs both gates, in this order: the internal secret
(`link_auth.require_gateway`), then the logger credential. The tenant and the datalogger are the
ones of the credential. A declaration writes admin metadata only, never the context broker.
"""
import json
import logging
from functools import wraps

from flask import Blueprint, jsonify, request

import link_auth
import link_store
import link_wire
from dataloggers import ApiError

logger = logging.getLogger(__name__)

link_bp = Blueprint('datalogger_link', __name__)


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


@link_bp.route('/internal/datalogger-link/v1/pair', methods=['POST'])
@_guard
def pair():
    link_auth.require_gateway()
    body = request.get_json(silent=True)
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
    except (ValueError, UnicodeDecodeError):
        doc = None
    return doc, len(raw)


@link_bp.route('/internal/datalogger-link/v1/declaration', methods=['PUT'])
@_guard
def put_declaration():
    link_auth.require_gateway()
    identity = link_auth.resolve_credential(request.headers.get(link_auth.CREDENTIAL_HEADER))
    if identity is None:
        raise ApiError(401, 'Unauthorized')
    if request.content_length is not None and request.content_length > link_wire.MAX_DECLARATION_BYTES:
        link_store.record_declaration_error(identity, 'too_large')
        return _rejected('too_large', 413)
    doc, size = _read_declaration()
    try:
        digest = link_store.save_declaration(identity, doc, size)
    except link_wire.WireError as exc:
        return _rejected(exc.reason, 413 if exc.reason == 'too_large' else 422)
    return jsonify({'hash': digest}), 200
