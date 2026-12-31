"""The schema no longer seeds the default api_keys row, and 133 removes it where an older 001 did."""
import hashlib
import os
import re

MIG = os.path.join(os.path.dirname(__file__), "..", "..", "config", "timescaledb", "migrations")
SEED_DIGEST = hashlib.sha256(b"admin-default-key").hexdigest()


def _read(name):
    with open(os.path.join(MIG, name), encoding="utf-8") as f:
        return f.read()


def test_base_schema_does_not_seed_the_default_row():
    sql = _read("001_complete_schema.sql")
    assert "admin-default-key" not in sql
    assert SEED_DIGEST not in sql


def test_removal_migration_targets_exactly_the_seeded_digest():
    sql = _read("133_remove_seeded_api_key_row.sql")
    assert re.search(r"DELETE\s+FROM\s+api_keys", sql, re.I)
    assert f"key_hash = '{SEED_DIGEST}'" in sql
    assert "key_type = 'admin'" in sql
