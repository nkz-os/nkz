"""Datalogger link routes that only the gateway may call (internal secret, no user session).

`POST /internal/datalogger-link/v1/pair` redeems a pairing code. Nothing here reads
`Authorization`, cookies, `X-API-Key`, `X-Tenant-ID` or `Fiware-Service`: the tenant is the
one stored with the code. Every failure of a code answers `401 {"error": "pairing_failed"}`;
a database or broker failure answers 5xx and never that.
"""
import logging
from functools import wraps

from flask import Blueprint, jsonify, request

import link_auth
import link_store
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
