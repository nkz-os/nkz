-- =============================================================================
-- 131 — Invitation and activation tables: privileges for named roles only
-- Idempotent. Privileges only; no data or structure change.
--
-- Migrations 004, 005 and 010 granted these tables and their sequences to PUBLIC.
-- Since 106 the core services connect as nkz_core, which owns them, so that grant
-- has no user left. Privileges granted to named roles are unchanged.
--
-- Run as nkz_core or a superuser. REVOKE by any other role only warns, so the
-- block checks the result and raises: it either applies whole or changes nothing.
--
-- Rollback: GRANT ALL PRIVILEGES ON the same tables and sequences TO PUBLIC.
-- =============================================================================

DO $$
DECLARE
    obj text;
    kind "char";
BEGIN
    FOREACH obj IN ARRAY ARRAY[
        'tenant_invitations', 'tenant_invitations_id_seq',
        'activation_codes', 'activation_codes_id_seq',
        'farmer_activations', 'farmer_activations_id_seq'
    ] LOOP
        SELECT c.relkind INTO kind FROM pg_class c
         WHERE c.oid = to_regclass(format('public.%I', obj));
        CONTINUE WHEN NOT FOUND;

        IF kind = 'S' THEN
            EXECUTE format('REVOKE ALL ON SEQUENCE public.%I FROM PUBLIC', obj);
        ELSE
            EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC', obj);
        END IF;

        IF EXISTS (
            SELECT 1 FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
             WHERE c.oid = to_regclass(format('public.%I', obj)) AND a.grantee = 0
        ) THEN
            RAISE EXCEPTION '131: % is still granted to PUBLIC: run as its owner, or the grant was made by another role', obj;
        END IF;
    END LOOP;
END $$;
