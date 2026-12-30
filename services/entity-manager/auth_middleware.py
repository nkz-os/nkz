"""Entity-manager specific decorators.

Request authentication lives in ``common.auth_middleware.require_auth`` (JWT only); every
blueprint imports it from there. This module keeps only the entity decorators that
``helpers.auth_helpers`` re-exports.
"""
from functools import wraps


def require_entity_ownership(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        # Check if user owns the entity (simplified implementation)
        # In a real implementation, you would check against the database
        return f(*args, **kwargs)

    return decorated
