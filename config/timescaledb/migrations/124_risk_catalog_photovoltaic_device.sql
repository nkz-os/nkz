-- Migration 124: risk catalogue rows for the official PhotovoltaicDevice type
-- Idempotent, expand-only. Copies the rows of migration 014 that target the old own type
-- PhotovoltaicInstallation under a new risk_code; the old rows stay until the contract step.
-- risk_code is UNIQUE, so the new row carries the suffix _PVDEVICE.
--
-- Roll back: DELETE FROM admin_platform.risk_catalog WHERE risk_code LIKE '%\_PVDEVICE';

INSERT INTO admin_platform.risk_catalog (
    risk_code, risk_name, risk_description,
    target_sdm_type, target_subtype,
    data_sources, risk_domain, evaluation_mode,
    model_type, model_config, severity_levels
)
SELECT
    rc.risk_code || '_PVDEVICE', rc.risk_name, rc.risk_description,
    'PhotovoltaicDevice', rc.target_subtype,
    rc.data_sources, rc.risk_domain, rc.evaluation_mode,
    rc.model_type, rc.model_config, rc.severity_levels
FROM admin_platform.risk_catalog rc
WHERE rc.target_sdm_type = 'PhotovoltaicInstallation'
  AND rc.risk_code NOT LIKE '%\_PVDEVICE'
  AND NOT EXISTS (
      SELECT 1 FROM admin_platform.risk_catalog n
      WHERE n.risk_code = rc.risk_code || '_PVDEVICE'
  )
ON CONFLICT (risk_code) DO NOTHING;
