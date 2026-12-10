-- Migration 125: datalogger link (pairing, declaration, routing) - admin metadata, not telemetry
-- Idempotent, expand-only. Only hashes are stored (credential, pairing code); never a secret.
-- Every table is owned by nkz_core under FORCE ROW LEVEL SECURITY with the tenant policy of
-- migration 109. The credential and pairing-code tables add one read path: a session that
-- presents the exact hash in app.datalogger_lookup_hash may read that single row before the
-- tenant is known (a separate FOR SELECT policy: one ALL policy with the hash in USING would also
-- let that session DELETE the row); every write always needs app.current_tenant.
--
-- Roll back: DROP TABLE public.sensor_profile_history, public.iot_datalogger_routing_history,
-- public.iot_datalogger_routed_outputs, public.iot_datalogger_declared_outputs,
-- public.iot_datalogger_declared_sensors, public.iot_datalogger_pairing_codes,
-- public.iot_datalogger_credentials, public.iot_datalogger_links;
-- DROP INDEX public.idx_sensor_profiles_instance_device;
-- DROP INDEX public.idx_iot_datalogger_declared_sensors_device;
-- (routing_stale goes with the table; on a database that already has it: ALTER TABLE public.iot_datalogger_links DROP COLUMN routing_stale;)
-- ALTER TABLE public.sensor_profiles DROP COLUMN instance_device_urn;
-- (device_update_pending goes with the table; on a database that already has it: ALTER TABLE public.iot_datalogger_declared_sensors DROP COLUMN device_update_pending;)

CREATE TABLE IF NOT EXISTS public.iot_datalogger_links (
    datalogger_id           uuid PRIMARY KEY,
    tenant_id               text NOT NULL CHECK (tenant_id <> ''),
    install_id              text,
    software                jsonb,
    routing_state           text NOT NULL CHECK (routing_state IN ('declared_only', 'platform')),
    mqtt_password_reissue_required boolean NOT NULL DEFAULT false,
    paired_at               timestamptz NOT NULL DEFAULT now(),
    last_seen_at            timestamptz,
    declaration             jsonb,
    declaration_hash        text,
    declaration_received_at timestamptz,
    declaration_error       text,
    routing_version         integer NOT NULL DEFAULT 0,
    routing_document        jsonb,
    routing_hash            text,
    applied_version         integer,
    applied_hash            text,
    applied_result          text,
    applied_report          jsonb,
    applied_at              timestamptz,
    FOREIGN KEY (datalogger_id, tenant_id) REFERENCES public.iot_dataloggers (id, tenant_id) ON DELETE CASCADE
);

-- Set when a routing rebuild failed (the logger may hold stale routing); cleared by the next successful rebuild.
ALTER TABLE public.iot_datalogger_links ADD COLUMN IF NOT EXISTS routing_stale boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS public.iot_datalogger_credentials (
    datalogger_id   uuid PRIMARY KEY,
    tenant_id       text NOT NULL CHECK (tenant_id <> ''),
    credential_hash text NOT NULL UNIQUE CHECK (credential_hash ~ '^[0-9a-f]{64}$'),
    issued_at       timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (datalogger_id, tenant_id) REFERENCES public.iot_dataloggers (id, tenant_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.iot_datalogger_pairing_codes (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    datalogger_id       uuid NOT NULL,
    tenant_id           text NOT NULL CHECK (tenant_id <> ''),
    code_hash           text NOT NULL UNIQUE CHECK (code_hash ~ '^[0-9a-f]{64}$'),
    issue_mqtt_password boolean NOT NULL,
    created_by          text NOT NULL,
    created_at          timestamptz NOT NULL DEFAULT now(),
    expires_at          timestamptz NOT NULL,
    used_at             timestamptz,
    FOREIGN KEY (datalogger_id, tenant_id) REFERENCES public.iot_dataloggers (id, tenant_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.iot_datalogger_declared_sensors (
    datalogger_id      uuid NOT NULL,
    tenant_id          text NOT NULL CHECK (tenant_id <> ''),
    sensor_uid         text NOT NULL,
    name               text NOT NULL,
    description        text,
    active             boolean NOT NULL,
    read_only          boolean NOT NULL,
    poll_seconds       numeric,
    maker              jsonb,
    legacy_external_id text,
    declared           boolean NOT NULL DEFAULT true,
    first_seen_at      timestamptz NOT NULL DEFAULT now(),
    last_seen_at       timestamptz NOT NULL DEFAULT now(),
    resumed_at         timestamptz,
    state              text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'incomplete', 'connected')),
    external_id        text,
    device_urn         text,
    profile_code       text,
    device_update_pending boolean NOT NULL DEFAULT false,
    PRIMARY KEY (datalogger_id, sensor_uid),
    FOREIGN KEY (datalogger_id, tenant_id) REFERENCES public.iot_dataloggers (id, tenant_id) ON DELETE CASCADE
);

ALTER TABLE public.iot_datalogger_declared_sensors ADD COLUMN IF NOT EXISTS device_update_pending boolean NOT NULL DEFAULT false;

CREATE INDEX IF NOT EXISTS idx_iot_datalogger_declared_sensors_device
    ON public.iot_datalogger_declared_sensors (tenant_id, device_urn)
    WHERE device_urn IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.iot_datalogger_declared_outputs (
    datalogger_id  uuid NOT NULL,
    tenant_id      text NOT NULL CHECK (tenant_id <> ''),
    sensor_uid     text NOT NULL,
    output_uid     text NOT NULL,
    name           text NOT NULL,
    unit           text,
    value_type     text NOT NULL,
    legacy_key     text,
    declared       boolean NOT NULL DEFAULT true,
    duplicate_name boolean NOT NULL DEFAULT false,
    first_seen_at  timestamptz NOT NULL DEFAULT now(),
    last_seen_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (datalogger_id, sensor_uid, output_uid),
    FOREIGN KEY (datalogger_id, tenant_id) REFERENCES public.iot_dataloggers (id, tenant_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.iot_datalogger_routed_outputs (
    datalogger_id   uuid NOT NULL,
    tenant_id       text NOT NULL CHECK (tenant_id <> ''),
    output_uid      text NOT NULL,
    first_routed_at timestamptz NOT NULL DEFAULT now(),
    stopped_at      timestamptz,
    stopped_by      text,
    PRIMARY KEY (datalogger_id, output_uid),
    FOREIGN KEY (datalogger_id, tenant_id) REFERENCES public.iot_dataloggers (id, tenant_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.iot_datalogger_routing_history (
    id            bigserial PRIMARY KEY,
    datalogger_id uuid NOT NULL,
    tenant_id     text NOT NULL CHECK (tenant_id <> ''),
    version       integer NOT NULL,
    hash          text NOT NULL,
    document      jsonb NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    created_by    text NOT NULL,
    FOREIGN KEY (datalogger_id, tenant_id) REFERENCES public.iot_dataloggers (id, tenant_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.sensor_profile_history (
    id         bigserial PRIMARY KEY,
    tenant_id  text NOT NULL CHECK (tenant_id <> ''),
    code       text NOT NULL,
    mapping    jsonb NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now(),
    changed_by text NOT NULL
);

ALTER TABLE public.iot_datalogger_links OWNER TO nkz_core;
ALTER TABLE public.iot_datalogger_credentials OWNER TO nkz_core;
ALTER TABLE public.iot_datalogger_pairing_codes OWNER TO nkz_core;
ALTER TABLE public.iot_datalogger_declared_sensors OWNER TO nkz_core;
ALTER TABLE public.iot_datalogger_declared_outputs OWNER TO nkz_core;
ALTER TABLE public.iot_datalogger_routed_outputs OWNER TO nkz_core;
ALTER TABLE public.iot_datalogger_routing_history OWNER TO nkz_core;
ALTER TABLE public.sensor_profile_history OWNER TO nkz_core;

ALTER TABLE public.iot_datalogger_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_links FORCE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_credentials FORCE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_pairing_codes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_pairing_codes FORCE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_declared_sensors ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_declared_sensors FORCE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_declared_outputs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_declared_outputs FORCE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_routed_outputs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_routed_outputs FORCE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_routing_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.iot_datalogger_routing_history FORCE ROW LEVEL SECURITY;
ALTER TABLE public.sensor_profile_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sensor_profile_history FORCE ROW LEVEL SECURITY;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'iot_datalogger_links' AND policyname = 'iot_datalogger_links_tenant_isolation') THEN
    CREATE POLICY iot_datalogger_links_tenant_isolation ON public.iot_datalogger_links
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'iot_datalogger_credentials' AND policyname = 'iot_datalogger_credentials_tenant_isolation') THEN
    CREATE POLICY iot_datalogger_credentials_tenant_isolation ON public.iot_datalogger_credentials
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'iot_datalogger_credentials' AND policyname = 'iot_datalogger_credentials_hash_lookup') THEN
    CREATE POLICY iot_datalogger_credentials_hash_lookup ON public.iot_datalogger_credentials FOR SELECT
      USING (credential_hash = current_setting('app.datalogger_lookup_hash', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'iot_datalogger_pairing_codes' AND policyname = 'iot_datalogger_pairing_codes_tenant_isolation') THEN
    CREATE POLICY iot_datalogger_pairing_codes_tenant_isolation ON public.iot_datalogger_pairing_codes
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'iot_datalogger_pairing_codes' AND policyname = 'iot_datalogger_pairing_codes_hash_lookup') THEN
    CREATE POLICY iot_datalogger_pairing_codes_hash_lookup ON public.iot_datalogger_pairing_codes FOR SELECT
      USING (code_hash = current_setting('app.datalogger_lookup_hash', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'iot_datalogger_declared_sensors' AND policyname = 'iot_datalogger_declared_sensors_tenant_isolation') THEN
    CREATE POLICY iot_datalogger_declared_sensors_tenant_isolation ON public.iot_datalogger_declared_sensors
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'iot_datalogger_declared_outputs' AND policyname = 'iot_datalogger_declared_outputs_tenant_isolation') THEN
    CREATE POLICY iot_datalogger_declared_outputs_tenant_isolation ON public.iot_datalogger_declared_outputs
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'iot_datalogger_routed_outputs' AND policyname = 'iot_datalogger_routed_outputs_tenant_isolation') THEN
    CREATE POLICY iot_datalogger_routed_outputs_tenant_isolation ON public.iot_datalogger_routed_outputs
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'iot_datalogger_routing_history' AND policyname = 'iot_datalogger_routing_history_tenant_isolation') THEN
    CREATE POLICY iot_datalogger_routing_history_tenant_isolation ON public.iot_datalogger_routing_history
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                 AND tablename = 'sensor_profile_history' AND policyname = 'sensor_profile_history_tenant_isolation') THEN
    CREATE POLICY sensor_profile_history_tenant_isolation ON public.sensor_profile_history
      USING (tenant_id = current_setting('app.current_tenant', true))
      WITH CHECK (tenant_id = current_setting('app.current_tenant', true));
  END IF;
END $$;

ALTER TABLE public.sensor_profiles ADD COLUMN IF NOT EXISTS instance_device_urn text;

CREATE UNIQUE INDEX IF NOT EXISTS idx_sensor_profiles_instance_device
    ON public.sensor_profiles (tenant_id, instance_device_urn)
    WHERE instance_device_urn IS NOT NULL;
