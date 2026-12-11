-- =============================================================================
-- Migration 127: `stemDiameter` in the observable-property catalogue
-- =============================================================================
-- Absolute diameter of a stem or trunk, in mm (Smart Data Models,
-- dataModel.Agrifood). `stemDiameterVariation` (migration 113) is another
-- quantity, the change over a period, and stays as it is.
--
-- Idempotent, expand-only. Run as a role that bypasses row-level security: the
-- table forces it, so any other role is refused and nothing is written.
-- =============================================================================

INSERT INTO public.observation_properties
    (tenant_id, name, domain, unit, default_medium, allowed_media, temporal_semantics,
     valid_min, valid_max, max_rate_per_hour, fusion, nearby_radius_m, max_age_s,
     min_coverage, sub_context_tolerance, has_model)
SELECT NULL, v.name, v.domain, v.unit, v.default_medium, v.allowed_media::text[], v.temporal_semantics,
       v.valid_min, v.valid_max, v.max_rate_per_hour, 'median', v.nearby_radius_m, v.max_age_s,
       v.min_coverage, v.sub_context_tolerance::jsonb, v.has_model
FROM (VALUES
    ('stemDiameter', 'plant', 'mm', 'plant', '{plant}', 'instant', 0::float8, 5000::float8, NULL::float8, 0::float8, 21600, 0.83::float8, '{}', false)
) AS v (name, domain, unit, default_medium, allowed_media, temporal_semantics,
        valid_min, valid_max, max_rate_per_hour, nearby_radius_m, max_age_s,
        min_coverage, sub_context_tolerance, has_model)
WHERE NOT EXISTS (
    SELECT 1 FROM public.observation_properties p
    WHERE p.tenant_id IS NULL AND p.name = v.name
)
ON CONFLICT ((COALESCE(tenant_id, '__global__')), name) DO NOTHING;
