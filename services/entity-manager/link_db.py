"""Datalogger link: a refusal is not a database error.

`get_db_connection_with_tenant` logs every exception raised inside its block at ERROR as a database
error, so a refused pairing code or an unknown datalogger would page like a failing database.
`refusing_after` wraps that context manager (the caller passes it, so each module keeps using its own
`get_db_connection_with_tenant`): an `ApiError` below 500 raised inside is held, the transaction is
rolled back, the block ends normally, and the refusal is raised afterwards. Anything else, and every
5xx, propagates through the block exactly as before.
"""
from contextlib import contextmanager

from dataloggers import ApiError


@contextmanager
def refusing_after(block):
    refusal = None
    with block as conn:
        try:
            yield conn
        except ApiError as exc:
            if exc.status >= 500:
                raise
            conn.rollback()             # nothing a refused request did stays
            refusal = exc
    if refusal is not None:
        raise refusal
