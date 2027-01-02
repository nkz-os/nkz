"""Migration 136 (module names per language) against a real PostgreSQL (throwaway server).

Skipped unless MODULE_NAMES_MIGRATION_PG_URL is set to a SUPERUSER url of a server that may be
written to. The test creates its own database and roles, and drops them at the end.
"""
import json
import os
import pathlib
import re
import uuid

import psycopg2
import pytest
from psycopg2 import errors, extensions

ADMIN_URL = os.environ.get("MODULE_NAMES_MIGRATION_PG_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="MODULE_NAMES_MIGRATION_PG_URL not set")

MIGRATION = (pathlib.Path(__file__).resolve().parents[3] / "config" / "timescaledb" / "migrations"
             / "136_module_names_i18n.sql").read_text(encoding="utf-8")
FIVE = {"es", "eu", "fr", "ca", "pt"}
SIX = FIVE | {"en"}


def _connect(dbname=None):
    conn = psycopg2.connect(extensions.make_dsn(ADMIN_URL, **({"dbname": dbname} if dbname else {})))
    conn.autocommit = True
    return conn


@pytest.fixture()
def db():
    name = "names_mig_" + uuid.uuid4().hex[:10]
    owner, other = name + "_owner", name + "_other"
    admin = _connect()
    cur = admin.cursor()
    cur.execute(f"CREATE ROLE {owner} NOLOGIN; CREATE ROLE {other} NOLOGIN")
    cur.execute(f"CREATE DATABASE {name}")
    conn = _connect(name)
    c = conn.cursor()
    c.execute(f"""
        CREATE TABLE marketplace_modules (
            id TEXT PRIMARY KEY, label TEXT, metadata JSONB DEFAULT '{{}}'::jsonb,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT '2026-01-01Z');
        ALTER TABLE marketplace_modules OWNER TO {owner};
        ALTER TABLE marketplace_modules ENABLE ROW LEVEL SECURITY;
        CREATE POLICY r ON marketplace_modules FOR SELECT USING (true);
        GRANT SELECT, UPDATE ON marketplace_modules TO {other};
        CREATE FUNCTION touch() RETURNS trigger LANGUAGE plpgsql AS
            $$BEGIN NEW.updated_at = clock_timestamp(); RETURN NEW; END$$;
        CREATE TRIGGER t BEFORE UPDATE ON marketplace_modules FOR EACH ROW EXECUTE FUNCTION touch();
    """)
    try:
        yield c, owner, other
    finally:
        conn.close()
        cur.execute(f"DROP DATABASE IF EXISTS {name}")
        cur.execute(f"DROP ROLE IF EXISTS {owner}; DROP ROLE IF EXISTS {other}")
        admin.close()


def _seed(cur, rows):
    for module_id, metadata in rows.items():
        cur.execute("INSERT INTO marketplace_modules (id, label, metadata) VALUES (%s, %s, %s::jsonb)",
                    (module_id, module_id, None if metadata is None else json.dumps(metadata)))


def _all(cur):
    cur.execute("SELECT id, metadata, updated_at FROM marketplace_modules")
    return {r[0]: (r[1], r[2]) for r in cur.fetchall()}


def _run(cur, role=None):
    """Run the file as it is, as `role`. Its own BEGIN/COMMIT needs autocommit on."""
    if role:
        cur.execute(f"SET ROLE {role}")
    try:
        cur.execute(MIGRATION)
    finally:
        cur.execute("ROLLBACK")
        cur.execute("RESET ROLE")


def test_fills_what_is_missing_and_keeps_the_rest(db):
    cur, owner, _ = db
    _seed(cur, {
        "weather": {"icon": "cloud", "description_i18n": {"es": "x"}},
        "risk": None,
        "sensors": {"label_i18n": None},
        "soil": {"label_i18n": {"es": "Suelo", "en": "Soil"}},
        "carbon": {"label_i18n": {"es": "Mi carbono", "eu": "  "}},
        "datahub": {"icon": "db"},
    })
    _run(cur, owner)
    got = {k: v[0] for k, v in _all(cur).items()}
    assert {k: set(got[k]["label_i18n"]) for k in got if k != "datahub"} == {
        "weather": FIVE, "risk": FIVE, "sensors": FIVE, "carbon": FIVE, "soil": SIX}
    assert got["weather"]["label_i18n"]["es"] == "Meteorología"
    assert (got["weather"]["icon"], got["weather"]["description_i18n"]) == ("cloud", {"es": "x"})
    assert got["soil"]["label_i18n"]["es"] == "Suelo"
    assert got["carbon"]["label_i18n"]["es"] == "Mi carbono"
    assert got["carbon"]["label_i18n"]["eu"] == "Karbonoa"
    assert got["datahub"] == {"icon": "db"}


def test_english_is_written_only_where_the_current_name_is_not_english(db):
    cur, owner, _ = db
    ids = re.findall(r"^    \('([a-z0-9-]+)', \$\$", MIGRATION, re.MULTILINE)
    assert len(ids) > 25
    _seed(cur, dict.fromkeys(ids, {}))
    _run(cur, owner)
    english = {k: v[0]["label_i18n"]["en"] for k, v in _all(cur).items() if "en" in v[0]["label_i18n"]}
    assert english == {
        "catastro-spain": "Spanish cadastre", "cue": "Farm logbook (CUE)",
        "field-operations": "Field operations", "hydrology": "Hydrology",
    }


def test_a_second_run_touches_no_row(db):
    cur, owner, _ = db
    _seed(cur, {"weather": {}, "soil": {"label_i18n": {"es": "Suelo", "en": "Soil"}}})
    _run(cur, owner)
    first = _all(cur)
    _run(cur, owner)
    assert _all(cur) == first


def test_a_role_that_row_security_limits_is_refused(db):
    cur, _, other = db
    _seed(cur, {"weather": {}})
    with pytest.raises(errors.RaiseException, match="row security"):
        _run(cur, other)
    assert _all(cur)["weather"][0] == {}
