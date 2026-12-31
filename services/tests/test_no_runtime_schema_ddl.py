"""Core services do not create database objects at run time.

Schema objects come from config/timescaledb/migrations, applied by an operator.
Service code only reads and writes rows, so its role needs no right to create
objects in a schema. A line that must mention such a statement for another
reason carries the marker ``schema-ddl: allow``.
"""
import pathlib
import re

SERVICES = pathlib.Path(__file__).resolve().parents[1]
ALLOW = "schema-ddl: allow"

DDL = re.compile(
    r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:UNIQUE\s+|UNLOGGED\s+)?"
    r"(?:TABLE|INDEX|SCHEMA|EXTENSION|FUNCTION|PROCEDURE|AGGREGATE|VIEW|MATERIALIZED\s+VIEW|"
    r"TRIGGER|TYPE|SEQUENCE)\b",
    re.IGNORECASE,
)


def _service_sources():
    for path in sorted(SERVICES.rglob("*.py")):
        rel = path.relative_to(SERVICES)
        if rel.parts[0] == "tests" or "tests" in rel.parts[1:-1] or rel.name.startswith("test_"):
            continue
        if any(part in {"node_modules", ".venv", "venv"} for part in rel.parts):
            continue
        yield rel, path


def _ddl_in(text):
    """(line number, line) of each statement; comment lines and allowed lines are blank.

    The whole text is searched, so a statement split over lines is found.
    """
    lines = text.splitlines()
    kept = ["" if (ln.lstrip().startswith("#") or ALLOW in ln) else ln for ln in lines]
    joined = "\n".join(kept)
    for m in DDL.finditer(joined):
        n = joined.count("\n", 0, m.start())
        yield n + 1, lines[n].strip()


def test_service_code_has_no_schema_ddl():
    found = []
    for rel, path in _service_sources():
        text = path.read_text(encoding="utf-8", errors="replace")
        found += [f"{rel}:{n}: {line}" for n, line in _ddl_in(text)]
    assert found == [], "schema DDL in service code; move it to a migration:\n" + "\n".join(found)


def test_the_scan_finds_the_statements_it_guards():
    for stmt in (
        "CREATE TABLE IF NOT EXISTS t (id int)",
        "create unique index if not exists i on t(id)",
        "CREATE OR REPLACE FUNCTION f() RETURNS int",
        "CREATE MATERIALIZED VIEW v AS SELECT 1",
        "CREATE UNLOGGED TABLE u (id int)",
        "CREATE AGGREGATE a (int) (sfunc = int4pl, stype = int)",
        'cur.execute("""\n    CREATE\n    TABLE t (id int)\n""")',
    ):
        assert list(_ddl_in(stmt)), stmt
    for text in (
        "# CREATE TABLE in a comment",
        "created_at",
        "CREATED_BY",
        "INSERT INTO platform_settings",
        "CREATE TEMP TABLE scratch (id int)",
        'logger.error("could not CREATE INDEX on the broker side")  # schema-ddl: allow',
    ):
        assert not list(_ddl_in(text)), text
