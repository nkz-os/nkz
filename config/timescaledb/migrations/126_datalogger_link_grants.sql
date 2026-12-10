-- Migration 126: datalogger link tables - privileges
-- Idempotent. The eight tables of migration 125 and the two sequences they own keep privileges
-- for their owner only. A database without the `nekazari` role is left as it is.

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nekazari') THEN
        REVOKE ALL ON TABLE
            public.iot_datalogger_links,
            public.iot_datalogger_credentials,
            public.iot_datalogger_pairing_codes,
            public.iot_datalogger_declared_sensors,
            public.iot_datalogger_declared_outputs,
            public.iot_datalogger_routed_outputs,
            public.iot_datalogger_routing_history,
            public.sensor_profile_history
        FROM nekazari;
        REVOKE ALL ON SEQUENCE
            public.iot_datalogger_routing_history_id_seq,
            public.sensor_profile_history_id_seq
        FROM nekazari;
    END IF;
END $$;
