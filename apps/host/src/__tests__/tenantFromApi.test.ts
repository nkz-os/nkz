import { describe, expect, it } from 'vitest';
import { tenantFromApi } from '../pages/admin/AdminManagement';

describe('tenantFromApi', () => {
  it('keeps deleted_at so a suspended tenant offers Restore', () => {
    const t = tenantFromApi({ tenant_id: 'acme', name: 'Acme', deleted_at: '2026-01-02T03:04:05' });
    expect(t.deleted_at).toBe('2026-01-02T03:04:05');
  });

  it('leaves an active tenant without deleted_at', () => {
    expect(tenantFromApi({ tenant_id: 'tenant-a', deleted_at: null }).deleted_at).toBeNull();
    expect(tenantFromApi({ tenant_id: 'tenant-a' }).deleted_at).toBeNull();
  });
});
