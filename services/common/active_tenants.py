"""The tenants background work runs for, in one place.

A suspended tenant (`deleted_at` set) keeps its data but nothing works on it
until it is restored. Every loop that walks the tenants uses this statement,
so none of them disagrees about who is active.
"""

ACTIVE_TENANT_IDS_SQL = (
    "SELECT DISTINCT tenant_id FROM tenants"
    " WHERE tenant_id IS NOT NULL AND deleted_at IS NULL"
)

# For statements over another table with a tenant_id column: `AND` + this.
TENANT_IS_ACTIVE_SQL = (
    "tenant_id IN (SELECT tenant_id FROM tenants WHERE deleted_at IS NULL)"
)

# Same bounds as telemetry-worker's strict read: a heal never waits on a stuck database.
CONNECT_TIMEOUT_SECONDS = 10
STATEMENT_TIMEOUT_MS = 10000


def read_active_tenant_ids(url):
    """The active tenant ids; raises when they cannot be read.

    For loops that write per tenant (subscription heals): an empty or guessed
    list must never stand in for an unreadable one, so there is no fallback.
    """
    if not url:
        raise RuntimeError("no database url, cannot read the active tenants")
    import psycopg2

    conn = psycopg2.connect(
        url, connect_timeout=CONNECT_TIMEOUT_SECONDS,
        options=f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
    )
    try:
        cur = conn.cursor()
        cur.execute(ACTIVE_TENANT_IDS_SQL)
        rows = cur.fetchall()
        cur.close()
        return [r[0] for r in rows]
    finally:
        conn.close()
