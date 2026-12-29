"""Core tables are granted to named roles."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

MIGRATIONS = Path(__file__).resolve().parents[2] / "config" / "timescaledb" / "migrations"
MIGRATION = MIGRATIONS / "131_core_table_grants.sql"
TABLES = ("tenant_invitations", "activation_codes", "farmer_activations")
OBJECTS = tuple(n for t in TABLES for n in (t, f"{t}_id_seq"))
CLOSED_BY_131 = set(OBJECTS)

_GRANT = re.compile(
    r"GRANT\s+[\w\s,]+?\s+ON\s+(?:TABLE\s+|SEQUENCE\s+)?([\w., ]+?)\s+TO\s+([^;]*)", re.IGNORECASE)

_NOT_A_TABLE = re.compile(r"(FUNCTION|SCHEMA|DATABASE)\b", re.IGNORECASE)


def _granted_to_public(sql: str) -> set[str]:
    sql = re.sub(r"--[^\n]*", "", sql).replace('"', "")
    found = set()
    for objects, grantees in _GRANT.findall(sql):
        if _NOT_A_TABLE.match(objects):
            continue
        if re.search(r"\bPUBLIC\b", grantees, re.IGNORECASE):
            found |= {o.strip().removeprefix("public.") for o in objects.split(",")}
    return found


def test_the_scan_sees_the_known_grants():
    assert _granted_to_public((MIGRATIONS / "010_tenant_invitations.sql").read_text()) == {
        "tenant_invitations", "tenant_invitations_id_seq"}
    assert _granted_to_public("GRANT SELECT ON a, public.b TO nkz_core, PUBLIC;") == {"a", "b"}
    assert _granted_to_public('GRANT ALL ON TABLE "public"."c" TO PUBLIC;') == {"c"}
    assert _granted_to_public("GRANT EXECUTE ON FUNCTION f(TEXT) TO PUBLIC;") == set()


def test_table_grants_name_their_roles():
    """Only the migrations that 131 follows grant a table to PUBLIC, and only the ones it covers."""
    files = [*MIGRATIONS.glob("*.sql"), *MIGRATIONS.parent.glob("*.sql")]
    public_grants = {p.name: _granted_to_public(p.read_text()) for p in files}
    public_grants = {name: objects for name, objects in public_grants.items() if objects}
    assert set(public_grants) == {
        "004-create-activation-codes.sql", "005-fix-activation-codes-permissions.sql", "010_tenant_invitations.sql"}
    assert set().union(*public_grants.values()) == CLOSED_BY_131


@pytest.fixture
def db(pg_schema_factory):
    """Superuser cursor on a database with the three tables as 004, 010 and 106 leave them."""
    import psycopg2

    conn = psycopg2.connect(pg_schema_factory(1))
    conn.autocommit = True
    cur = conn.cursor()
    for role in ("nkz_module_test", "nekazari"):
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
        if not cur.fetchone():
            cur.execute(f"CREATE ROLE {role} NOLOGIN")
    for t in TABLES:
        cur.execute(f"DROP TABLE IF EXISTS public.{t} CASCADE")
        cur.execute(f"CREATE TABLE public.{t} (id SERIAL PRIMARY KEY, note TEXT)")
        for grantee in ("PUBLIC", "nekazari"):
            cur.execute(f"GRANT ALL PRIVILEGES ON TABLE public.{t} TO {grantee}")
            cur.execute(f"GRANT ALL PRIVILEGES ON SEQUENCE public.{t}_id_seq TO {grantee}")
        cur.execute(f"ALTER TABLE public.{t} OWNER TO nkz_core")
    cur.execute("GRANT USAGE ON SCHEMA public TO nkz_core, nkz_module_test, nekazari")
    yield cur
    conn.close()


def _allowed(cur, role, statement):
    import psycopg2

    cur.execute(f"SET ROLE {role}")
    try:
        cur.execute(statement)
        return True
    except psycopg2.errors.InsufficientPrivilege:
        return False
    finally:
        cur.execute("RESET ROLE")


def _statements(table):
    return (f"SELECT * FROM public.{table}", f"INSERT INTO public.{table} (note) VALUES ('x')",
            f"UPDATE public.{table} SET note = 'y'", f"DELETE FROM public.{table}",
            f"SELECT nextval('public.{table}_id_seq')")


@pytest.mark.pg_integration
@pytest.mark.parametrize("runner", ["nkz_core", None], ids=["owner", "superuser"])
def test_only_the_owner_and_named_roles_keep_access(db, runner):
    statements = [s for t in TABLES for s in _statements(t)]
    assert all(_allowed(db, "nkz_module_test", s) for s in statements)
    for _ in range(2):
        if runner:
            db.execute(f"SET ROLE {runner}")
        db.execute(MIGRATION.read_text())
        db.execute("RESET ROLE")
        assert not any(_allowed(db, "nkz_module_test", s) for s in statements)
        assert all(_allowed(db, role, s) for role in ("nkz_core", "nekazari") for s in statements)


@pytest.mark.pg_integration
def test_another_role_cannot_run_it_silently(db):
    import psycopg2

    db.execute("SET ROLE nkz_module_test")
    with pytest.raises(psycopg2.errors.RaiseException, match="still granted to PUBLIC"):
        db.execute(MIGRATION.read_text())
    db.execute("RESET ROLE")
    assert _allowed(db, "nkz_module_test", "SELECT * FROM public.activation_codes")


@pytest.mark.pg_integration
def test_missing_tables_are_skipped(db):
    for t in TABLES[1:]:
        db.execute(f"DROP TABLE public.{t} CASCADE")
    db.execute(MIGRATION.read_text())
    assert not _allowed(db, "nkz_module_test", "SELECT * FROM public.tenant_invitations")
