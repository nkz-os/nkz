-- =============================================================================
-- 135: telemetry_tenant_cutoffs, the instant before which a tenant's telemetry was erased
-- =============================================================================
-- One row per tenant whose telemetry was deleted up to an instant. The telemetry
-- worker writes no reading of that tenant observed before it, whatever the path
-- (live queue, late queue, redrive): otherwise an erased reading would come back.
--
-- A cutoff only moves forward: it is a midnight UTC in the past; an UPDATE that
-- lowers it, or a DELETE, is refused; every change keeps the previous row in
-- telemetry_tenant_cutoff_history with who set it and why. TRUNCATE is refused too.
-- The history only grows: UPDATE, DELETE and TRUNCATE on it are refused. set_at is
-- always the database's clock. set_by is a role or session id, never a person's
-- name or address: the row is kept for good (also when the tenant is deleted).
--
-- Additive and idempotent: new tables, functions and triggers only; one transaction.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.telemetry_tenant_cutoffs (
    tenant_id  TEXT PRIMARY KEY CHECK (tenant_id <> ''),
    cutoff     TIMESTAMPTZ NOT NULL
               CHECK (isfinite(cutoff)
                      AND cutoff = date_trunc('day', cutoff AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'),
    set_by     TEXT NOT NULL CHECK (set_by <> ''),
    reason     TEXT NOT NULL CHECK (reason <> ''),
    set_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.telemetry_tenant_cutoff_history (
    id          BIGSERIAL PRIMARY KEY,
    tenant_id   TEXT NOT NULL,
    cutoff      TIMESTAMPTZ NOT NULL,
    set_by      TEXT NOT NULL,
    reason      TEXT NOT NULL,
    set_at      TIMESTAMPTZ NOT NULL,
    replaced_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE public.telemetry_tenant_cutoffs OWNER TO nkz_core;
ALTER TABLE public.telemetry_tenant_cutoff_history OWNER TO nkz_core;
ALTER SEQUENCE public.telemetry_tenant_cutoff_history_id_seq OWNER TO nkz_core;

CREATE OR REPLACE FUNCTION public.telemetry_tenant_cutoffs_forward_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'a telemetry cutoff is never removed (tenant %)', OLD.tenant_id;
    END IF;
    IF NEW.cutoff > now() THEN
        RAISE EXCEPTION 'a telemetry cutoff cannot be in the future (%)', NEW.cutoff;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.tenant_id <> OLD.tenant_id THEN
            RAISE EXCEPTION 'a telemetry cutoff keeps its tenant';
        END IF;
        IF NEW.cutoff < OLD.cutoff THEN
            RAISE EXCEPTION 'a telemetry cutoff only moves forward (% < %)', NEW.cutoff, OLD.cutoff;
        END IF;
        INSERT INTO public.telemetry_tenant_cutoff_history (tenant_id, cutoff, set_by, reason, set_at)
        VALUES (OLD.tenant_id, OLD.cutoff, OLD.set_by, OLD.reason, OLD.set_at);
    END IF;
    NEW.set_at := now();
    RETURN NEW;
END $$;
ALTER FUNCTION public.telemetry_tenant_cutoffs_forward_only() OWNER TO nkz_core;

CREATE OR REPLACE FUNCTION public.telemetry_tenant_cutoffs_no_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'telemetry cutoffs are never removed';
END $$;
ALTER FUNCTION public.telemetry_tenant_cutoffs_no_truncate() OWNER TO nkz_core;

CREATE OR REPLACE FUNCTION public.telemetry_tenant_cutoff_history_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the telemetry cutoff history only grows';
END $$;
ALTER FUNCTION public.telemetry_tenant_cutoff_history_append_only() OWNER TO nkz_core;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'telemetry_tenant_cutoffs_forward_only'
                 AND tgrelid = 'public.telemetry_tenant_cutoffs'::regclass) THEN
    CREATE TRIGGER telemetry_tenant_cutoffs_forward_only
      BEFORE INSERT OR UPDATE OR DELETE ON public.telemetry_tenant_cutoffs
      FOR EACH ROW EXECUTE FUNCTION public.telemetry_tenant_cutoffs_forward_only();
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'telemetry_tenant_cutoffs_no_truncate'
                 AND tgrelid = 'public.telemetry_tenant_cutoffs'::regclass) THEN
    CREATE TRIGGER telemetry_tenant_cutoffs_no_truncate
      BEFORE TRUNCATE ON public.telemetry_tenant_cutoffs
      FOR EACH STATEMENT EXECUTE FUNCTION public.telemetry_tenant_cutoffs_no_truncate();
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'telemetry_tenant_cutoff_history_append_only'
                 AND tgrelid = 'public.telemetry_tenant_cutoff_history'::regclass) THEN
    CREATE TRIGGER telemetry_tenant_cutoff_history_append_only
      BEFORE UPDATE OR DELETE ON public.telemetry_tenant_cutoff_history
      FOR EACH ROW EXECUTE FUNCTION public.telemetry_tenant_cutoff_history_append_only();
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'telemetry_tenant_cutoff_history_no_truncate'
                 AND tgrelid = 'public.telemetry_tenant_cutoff_history'::regclass) THEN
    CREATE TRIGGER telemetry_tenant_cutoff_history_no_truncate
      BEFORE TRUNCATE ON public.telemetry_tenant_cutoff_history
      FOR EACH STATEMENT EXECUTE FUNCTION public.telemetry_tenant_cutoff_history_append_only();
  END IF;
END $$;

-- The worker reads every tenant as the owner (RLS enabled, not FORCEd), like notification_inbox.
ALTER TABLE public.telemetry_tenant_cutoffs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.telemetry_tenant_cutoff_history ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'telemetry_tenant_cutoffs'
                 AND policyname = 'telemetry_tenant_cutoffs_tenant_isolation') THEN
    CREATE POLICY telemetry_tenant_cutoffs_tenant_isolation ON public.telemetry_tenant_cutoffs
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'telemetry_tenant_cutoff_history'
                 AND policyname = 'telemetry_tenant_cutoff_history_tenant_isolation') THEN
    CREATE POLICY telemetry_tenant_cutoff_history_tenant_isolation ON public.telemetry_tenant_cutoff_history
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
END $$;

COMMIT;
