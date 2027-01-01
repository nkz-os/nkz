-- =============================================================================
-- 135: telemetry_tenant_cutoffs, the instant before which a tenant's telemetry was erased
-- =============================================================================
-- One row per tenant whose telemetry was deleted up to an instant. While the
-- cutoff is in force (retired_at IS NULL) the telemetry worker writes no reading
-- of that tenant observed before it, whatever the path (live queue, late queue,
-- redrive): otherwise an erased reading would come back.
--
-- The row is never deleted and the cutoff is never lowered in place. The only
-- changes, each one keeping the previous row in telemetry_tenant_cutoff_history:
--   1. advance: a later cutoff while it is in force;
--   2. retire: retired_by and retire_reason together (retired_at is the
--      database's clock), nothing else changed. Refused while that tenant still
--      has a reading older than the cutoff in notification_inbox (any queue),
--      notification_inbox_dead (except the rows this cutoff refused) or
--      telemetry_events_dlq. Used before loading history older than the cutoff;
--   3. re-arm: after a retirement, a new cutoff with the retirement cleared.
-- A cutoff is a midnight UTC in the past. DELETE and TRUNCATE are refused; the
-- history only grows. set_at is always the database's clock. set_by and
-- retired_by are a role or session id, never a person's name or address: the
-- row is kept for good (also when the tenant is deleted).
--
-- Additive and idempotent: new tables, functions and triggers only; one transaction.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.telemetry_tenant_cutoffs (
    tenant_id     TEXT PRIMARY KEY CHECK (tenant_id <> ''),
    cutoff        TIMESTAMPTZ NOT NULL
                  CHECK (isfinite(cutoff)
                         AND cutoff = date_trunc('day', cutoff AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'),
    set_by        TEXT NOT NULL CHECK (set_by <> ''),
    reason        TEXT NOT NULL CHECK (reason <> ''),
    set_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    retired_at    TIMESTAMPTZ,
    retired_by    TEXT CHECK (retired_by <> ''),
    retire_reason TEXT CHECK (retire_reason <> ''),
    CONSTRAINT telemetry_tenant_cutoffs_retired_together
        CHECK ((retired_at IS NULL) = (retired_by IS NULL) AND (retired_by IS NULL) = (retire_reason IS NULL))
);

CREATE TABLE IF NOT EXISTS public.telemetry_tenant_cutoff_history (
    id            BIGSERIAL PRIMARY KEY,
    tenant_id     TEXT NOT NULL,
    cutoff        TIMESTAMPTZ NOT NULL,
    set_by        TEXT NOT NULL,
    reason        TEXT NOT NULL,
    set_at        TIMESTAMPTZ NOT NULL,
    retired_at    TIMESTAMPTZ,
    retired_by    TEXT,
    retire_reason TEXT,
    replaced_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE public.telemetry_tenant_cutoffs OWNER TO nkz_core;
ALTER TABLE public.telemetry_tenant_cutoff_history OWNER TO nkz_core;
ALTER SEQUENCE public.telemetry_tenant_cutoff_history_id_seq OWNER TO nkz_core;

CREATE OR REPLACE FUNCTION public.telemetry_tenant_cutoffs_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'a telemetry cutoff is never removed (tenant %); retire it instead', OLD.tenant_id;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.retired_at IS NOT NULL OR NEW.retired_by IS NOT NULL OR NEW.retire_reason IS NOT NULL THEN
            RAISE EXCEPTION 'a new telemetry cutoff is in force: it is not inserted retired';
        END IF;
        IF NEW.cutoff > now() THEN
            RAISE EXCEPTION 'a telemetry cutoff cannot be in the future (%)', NEW.cutoff;
        END IF;
        NEW.set_at := now();
        RETURN NEW;
    END IF;

    IF NEW.tenant_id <> OLD.tenant_id THEN
        RAISE EXCEPTION 'a telemetry cutoff keeps its tenant';
    END IF;
    IF OLD.retired_at IS NULL THEN
        IF NEW.retired_at IS NULL AND NEW.retired_by IS NULL AND NEW.retire_reason IS NULL THEN
            -- 1. advance
            IF NEW.cutoff < OLD.cutoff THEN
                RAISE EXCEPTION 'a telemetry cutoff only moves forward (% < %); retire it instead', NEW.cutoff, OLD.cutoff;
            END IF;
            IF NEW.cutoff > now() THEN
                RAISE EXCEPTION 'a telemetry cutoff cannot be in the future (%)', NEW.cutoff;
            END IF;
            NEW.set_at := now();
        ELSE
            -- 2. retire
            IF NEW.retired_by IS NULL OR NEW.retire_reason IS NULL THEN
                RAISE EXCEPTION 'retiring a telemetry cutoff needs retired_by and retire_reason';
            END IF;
            IF NEW.cutoff IS DISTINCT FROM OLD.cutoff OR NEW.set_by IS DISTINCT FROM OLD.set_by
               OR NEW.reason IS DISTINCT FROM OLD.reason THEN
                RAISE EXCEPTION 'retiring a telemetry cutoff changes nothing else';
            END IF;
            IF EXISTS (SELECT 1 FROM public.notification_inbox
                        WHERE tenant_id = OLD.tenant_id AND observed_at < OLD.cutoff)
               OR EXISTS (SELECT 1 FROM public.notification_inbox_dead
                           WHERE tenant_id = OLD.tenant_id AND observed_at < OLD.cutoff
                             AND last_error IS DISTINCT FROM 'before_tenant_cutoff')
               OR EXISTS (SELECT 1 FROM public.telemetry_events_dlq
                           WHERE tenant_id = OLD.tenant_id AND observed_at < OLD.cutoff) THEN
                RAISE EXCEPTION 'tenant % still has readings older than its cutoff queued: not retired', OLD.tenant_id;
            END IF;
            NEW.retired_at := now();
            NEW.set_at := OLD.set_at;
        END IF;
    ELSE
        -- 3. re-arm (the only change a retired cutoff takes)
        IF NEW.retired_at IS NOT NULL OR NEW.retired_by IS NOT NULL OR NEW.retire_reason IS NOT NULL THEN
            RAISE EXCEPTION 'a retired telemetry cutoff only changes by re-arming: clear the retirement';
        END IF;
        IF NEW.cutoff > now() THEN
            RAISE EXCEPTION 'a telemetry cutoff cannot be in the future (%)', NEW.cutoff;
        END IF;
        NEW.set_at := now();
    END IF;
    INSERT INTO public.telemetry_tenant_cutoff_history
        (tenant_id, cutoff, set_by, reason, set_at, retired_at, retired_by, retire_reason)
    VALUES (OLD.tenant_id, OLD.cutoff, OLD.set_by, OLD.reason, OLD.set_at,
            OLD.retired_at, OLD.retired_by, OLD.retire_reason);
    RETURN NEW;
END $$;
ALTER FUNCTION public.telemetry_tenant_cutoffs_guard() OWNER TO nkz_core;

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
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'telemetry_tenant_cutoffs_guard'
                 AND tgrelid = 'public.telemetry_tenant_cutoffs'::regclass) THEN
    CREATE TRIGGER telemetry_tenant_cutoffs_guard
      BEFORE INSERT OR UPDATE OR DELETE ON public.telemetry_tenant_cutoffs
      FOR EACH ROW EXECUTE FUNCTION public.telemetry_tenant_cutoffs_guard();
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
