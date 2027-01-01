"""FastAPI dependencies for database access."""

from typing import Optional

from common.tenant_constants import SHARED_TENANT
import psycopg2
from psycopg2.extras import RealDictCursor

from app.config import settings

CONNECT_TIMEOUT_S = 5


def get_db_connection(tenant_id: str = SHARED_TENANT, statement_timeout_ms: Optional[int] = None):
    """Get a database connection with tenant context set.

    ``statement_timeout_ms`` makes the server itself cancel any statement of the
    transaction that runs longer (``psycopg2.errors.QueryCanceled``).
    """
    conn = psycopg2.connect(settings.postgres_url, connect_timeout=CONNECT_TIMEOUT_S)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
            )
            if statement_timeout_ms is not None:
                cur.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    (str(int(statement_timeout_ms)),),
                )
    except Exception:
        # Without its tenant and its limit the connection must not be used.
        conn.close()
        raise
    return conn


def get_db_cursor(conn, cursor_factory=RealDictCursor):
    """Create a cursor from a connection."""
    return conn.cursor(cursor_factory=cursor_factory)
