-- =============================================================================
-- 134 — platform_settings is created by a migration
-- Idempotent. Creates the table only where it is missing; existing rows are kept.
--
-- entity-manager used to create this table on demand. The table now comes from
-- here, with the same columns, and is owned by nkz_core like the other core
-- tables (see 106). Apply this before deploying an entity-manager that no
-- longer creates it.
--
-- Run as nkz_core or a superuser.
--
-- Rollback: none needed; the table is the one entity-manager created before.
-- =============================================================================

CREATE TABLE IF NOT EXISTS public.platform_settings (
    key TEXT PRIMARY KEY,
    value_json JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by TEXT
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nkz_core') THEN
        ALTER TABLE public.platform_settings OWNER TO nkz_core;
    END IF;
END $$;

-- The database grants what `postgres` creates here to the legacy role; this table is its owner's only.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nekazari') THEN
        REVOKE ALL ON TABLE public.platform_settings FROM nekazari;
    END IF;
END $$;
