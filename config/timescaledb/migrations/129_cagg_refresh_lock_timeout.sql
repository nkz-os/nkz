-- =============================================================================
-- Migration 129: continuous aggregate refresh that gives up on a busy lock (expand)
-- =============================================================================
-- A refresh policy waits for an exclusive lock on the invalidation threshold
-- table. While it waits, every INSERT into the source hypertable queues behind
-- it. Anything holding a shared lock on that table for minutes (a logical dump,
-- for one) then stalls telemetry writes for as long.
--
-- This adds one job per continuous aggregate that runs the same refresh window
-- as its policy, but with lock_timeout set in the job's own session: on a busy
-- lock the run fails (55P03), writers are not held, and the scheduler retries.
--
-- Apply connected (logged in) as nkz_core, the owner of the aggregates: the
-- procedure and the jobs belong to nkz_core and run with its rights. Grants on existing
-- objects are unchanged.
--
-- The whole migration is one block: run by any other role (a superuser
-- included) it raises and creates nothing, so an installation that applies
-- migrations as postgres (the docker-compose runner) keeps the refresh
-- policies and goes without this fix.
--
-- The procedure refuses to refresh if a relation of the aggregate's chain is
-- not owned by the running role or has FORCE ROW LEVEL SECURITY: the refresh
-- would see no rows and empty the window. Those tables cannot move to FORCE
-- without changing this job.
--
-- Expand only: the existing refresh policies stay. Migration 130 removes them
-- once these jobs have run cleanly.
--
-- Idempotent: a job already present for an aggregate is left as it is.
-- Rollback (before 130), connected as nkz_core:
--   SELECT delete_job(job_id) FROM timescaledb_information.jobs
--    WHERE proc_schema = 'public' AND proc_name = 'nkz_refresh_cagg_nowait';
--   DROP PROCEDURE IF EXISTS public.nkz_refresh_cagg_nowait(integer, jsonb);
-- =============================================================================

SET lock_timeout = '5s';

DO $mig$
DECLARE
    r record;
    v_job integer;
BEGIN
    IF NOT pg_catalog.texteq(pg_catalog.current_setting('is_superuser'), 'off')
       OR NOT pg_catalog.texteq(session_user::text, 'nkz_core')
       OR NOT pg_catalog.texteq(
              coalesce((SELECT a.usename::text FROM pg_catalog.pg_stat_activity a
                         WHERE a.pid OPERATOR(pg_catalog.=) pg_catalog.pg_backend_pid()), ''),
              'nkz_core') THEN
        RAISE EXCEPTION '129: connect as nkz_core, not as a superuser or another role; nothing changed';
    END IF;

    EXECUTE $ddl$
CREATE OR REPLACE PROCEDURE public.nkz_refresh_cagg_nowait(job_id integer, config jsonb)
LANGUAGE plpgsql
AS $proc$
DECLARE
    v_cagg   pg_catalog.regclass;
    v_start  interval;
    v_end    interval;
    v_rels   integer;
    v_bad    text;
BEGIN
    IF config IS NULL OR config->>'cagg'::text IS NULL
       OR config->>'start_offset'::text IS NULL OR config->>'end_offset'::text IS NULL THEN
        RAISE EXCEPTION 'nkz_refresh_cagg_nowait: config needs cagg, start_offset and end_offset (job %)', job_id;
    END IF;
    v_cagg  := (config->>'cagg'::text)::pg_catalog.regclass;
    v_start := (config->>'start_offset'::text)::interval;
    v_end   := (config->>'end_offset'::text)::interval;
    -- The source and the materialization must be owned by the running role and
    -- not under FORCE ROW LEVEL SECURITY, or the refresh would see no rows.
    SELECT pg_catalog.count(*),
           pg_catalog.string_agg(c.oid::pg_catalog.regclass::text, ', ')
             FILTER (WHERE c.relforcerowsecurity OR c.relowner <> (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = current_user))
      INTO v_rels, v_bad
      FROM _timescaledb_catalog.continuous_agg ca
      JOIN pg_catalog.pg_class cv ON cv.relname = ca.user_view_name
      JOIN pg_catalog.pg_namespace nv ON nv.oid = cv.relnamespace AND nv.nspname = ca.user_view_schema
      JOIN _timescaledb_catalog.hypertable h ON h.id IN (ca.mat_hypertable_id, ca.raw_hypertable_id)
      JOIN pg_catalog.pg_namespace nh ON nh.nspname = h.schema_name
      JOIN pg_catalog.pg_class c ON c.relnamespace = nh.oid AND c.relname = h.table_name
     WHERE cv.oid OPERATOR(pg_catalog.=) v_cagg::pg_catalog.oid;
    IF v_rels <> 2 OR v_bad IS NOT NULL THEN
        RAISE EXCEPTION 'nkz_refresh_cagg_nowait: % not refreshed; relations not owned by % or under FORCE row security: % (job %)',
            v_cagg, current_user, coalesce(v_bad, 'chain not found'), job_id;
    END IF;
    -- Session-level on purpose: the job worker runs only this procedure.
    PERFORM pg_catalog.set_config('lock_timeout', coalesce(config->>'lock_timeout'::text, '1s'), false);
    CALL refresh_continuous_aggregate(v_cagg, pg_catalog.now() - v_start, pg_catalog.now() - v_end);
END
$proc$
$ddl$;

    REVOKE ALL ON PROCEDURE public.nkz_refresh_cagg_nowait(integer, jsonb) FROM PUBLIC;
    COMMENT ON PROCEDURE public.nkz_refresh_cagg_nowait(integer, jsonb) IS
        'Refreshes a continuous aggregate over [now()-start_offset, now()-end_offset) with a session lock_timeout; scheduled by migration 129.';

    -- Same windows and intervals as the policies of migrations 067, 068 and 069.
    FOR r IN
        SELECT * FROM (VALUES
            ('public.telemetry_10m', interval '5 minutes',  '30 days',   '5 minutes'),
            ('public.telemetry_1h',  interval '15 minutes', '365 days',  '15 minutes'),
            ('public.telemetry_1d',  interval '1 hour',     '1825 days', '1 hour')
        ) AS t(cagg, every, start_offset, end_offset)
    LOOP
        IF pg_catalog.to_regclass(r.cagg) IS NULL THEN
            RAISE NOTICE '129: % does not exist, skipped', r.cagg;
            CONTINUE;
        END IF;
        IF EXISTS (SELECT 1 FROM timescaledb_information.jobs
                   WHERE proc_schema = 'public' AND proc_name = 'nkz_refresh_cagg_nowait'
                     AND config->>'cagg'::text = r.cagg) THEN
            RAISE NOTICE '129: job for % already present', r.cagg;
            CONTINUE;
        END IF;
        v_job := add_job('public.nkz_refresh_cagg_nowait', r.every,
                         config => pg_catalog.jsonb_build_object('cagg', r.cagg,
                                                                 'start_offset', r.start_offset,
                                                                 'end_offset', r.end_offset,
                                                                 'lock_timeout', '1s'));
        PERFORM alter_job(v_job, retry_period => r.every);
        RAISE NOTICE '129: job % added for %', v_job, r.cagg;
    END LOOP;
END
$mig$;
