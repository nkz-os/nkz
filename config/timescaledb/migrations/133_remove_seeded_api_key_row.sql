-- =============================================================================
-- 133 — Remove the default api_keys row seeded by 001
-- Idempotent: deletes at most that one row, matched by its stored digest and type;
-- a no-op where it is absent. 001 no longer inserts it on new installs.
--
-- Rollback: none needed; the row is not used by any service.
-- =============================================================================

DELETE FROM api_keys
WHERE key_hash = '72644232005d8a551cfdb2fdb0fcf13ab15b93a57d6425925e39c93a53b7eeaa'
  AND key_type = 'admin';
