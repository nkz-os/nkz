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


class DeviceUpdatePending(ApiError):
    """502: a placed sensor's Device update is not confirmed, so no document is built.

    A deliberate hold, not a database failure: `refusing_after` defers it like a refusal (nothing is
    logged as a database error), but it stays a 5xx, so `link_routing.rebuild` marks the logger stale.
    """

    def __init__(self, sensor_uids):
        super().__init__(502, "Device update pending", "routing")
        self.sensor_uids = sorted(sensor_uids)


@contextmanager
def refusing_after(block):
    refusal = None
    with block as conn:
        try:
            yield conn
        except ApiError as exc:
            if exc.status >= 500 and not isinstance(exc, DeviceUpdatePending):
                raise
            conn.rollback()             # nothing a refused request did stays
            refusal = exc
    if refusal is not None:
        raise refusal
