-- =============================================================================
-- Migration 130: remove the continuous aggregate refresh policies (contract of 129)
-- =============================================================================
-- Apply only after the jobs of migration 129 have run cleanly (each with
-- successful runs and no errors other than lock timeouts). From then on those
-- jobs are the only refresh of telemetry_10m, telemetry_1h and telemetry_1d.
-- Compression policies are not touched. Apply connected as nkz_core, like 129.
--
-- Guard: stops without changes unless each of the three aggregates has its
-- migration-129 job scheduled and succeeding (a success within the last three
-- intervals), so the aggregates are never left without a working refresh.
-- Apply outside the backup windows. The re-created policies of the rollback
-- belong to nkz_core, the aggregate owner: same refresh, possibly a different
-- job owner than before.
-- One block: run by any other role it raises and removes nothing.
-- Idempotent: a policy already removed is skipped.
-- Rollback, connected as nkz_core:
--   SELECT add_continuous_aggregate_policy('public.telemetry_10m', start_offset => INTERVAL '30 days',   end_offset => INTERVAL '5 minutes',  schedule_interval => INTERVAL '5 minutes',  if_not_exists => true);
--   SELECT add_continuous_aggregate_policy('public.telemetry_1h',  start_offset => INTERVAL '365 days',  end_offset => INTERVAL '15 minutes', schedule_interval => INTERVAL '15 minutes', if_not_exists => true);
--   SELECT add_continuous_aggregate_policy('public.telemetry_1d',  start_offset => INTERVAL '1825 days', end_offset => INTERVAL '1 hour',     schedule_interval => INTERVAL '1 hour',     if_not_exists => true);
--   then, if 129 is rolled back too, its own rollback.
-- =============================================================================

SET lock_timeout = '5s';

DO $$
DECLARE
    v_cagg text;
BEGIN
    IF NOT pg_catalog.texteq(pg_catalog.current_setting('is_superuser'), 'off')
       OR NOT pg_catalog.texteq(session_user::text, 'nkz_core')
       OR NOT pg_catalog.texteq(
              coalesce((SELECT a.usename::text FROM pg_catalog.pg_stat_activity a
                         WHERE a.pid OPERATOR(pg_catalog.=) pg_catalog.pg_backend_pid()), ''),
              'nkz_core') THEN
        RAISE EXCEPTION '130: connect as nkz_core, not as a superuser or another role; nothing changed';
    END IF;

    FOREACH v_cagg IN ARRAY ARRAY['public.telemetry_10m', 'public.telemetry_1h', 'public.telemetry_1d']
    LOOP
        IF to_regclass(v_cagg) IS NULL THEN
            CONTINUE;
        END IF;
        IF NOT EXISTS (SELECT 1 FROM timescaledb_information.jobs j
                       JOIN timescaledb_information.job_stats s USING (job_id)
                       WHERE j.proc_schema = 'public' AND j.proc_name = 'nkz_refresh_cagg_nowait'
                         AND j.config->>'cagg'::text = v_cagg AND j.scheduled
                         AND s.total_successes > 0
                         AND s.last_successful_finish > now() - 3::float8 * j.schedule_interval) THEN
            RAISE EXCEPTION '130: % has no scheduled, recently successful job from migration 129; nothing removed', v_cagg;
        END IF;
    END LOOP;

    FOREACH v_cagg IN ARRAY ARRAY['public.telemetry_10m', 'public.telemetry_1h', 'public.telemetry_1d']
    LOOP
        IF to_regclass(v_cagg) IS NOT NULL THEN
            PERFORM remove_continuous_aggregate_policy(v_cagg::regclass, if_exists => true);
            RAISE NOTICE '130: refresh policy of % removed', v_cagg;
        END IF;
    END LOOP;
END
$$;
