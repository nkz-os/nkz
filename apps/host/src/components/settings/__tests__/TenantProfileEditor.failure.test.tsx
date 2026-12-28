/** TenantProfileEditor: a refused change shows its reason; a failing server shows none of its text. */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

const { patch } = vi.hoisted(() => ({ patch: vi.fn() }));
vi.mock('@/services/api', () => ({ default: { patch } }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn(), debug: vi.fn(), log: vi.fn() } }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));
// One object for every render: the form reloads itself whenever the profile changes identity.
const { session } = vi.hoisted(() => ({
  session: { tenantProfile: { tenant_id: 'acme', tenant_name: 'Acme' }, refreshTenantProfile: () => undefined, hasRole: () => true },
}));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => session }));

import { TenantProfileEditor } from '../TenantProfileEditor';

const save = () => {
  const { container } = render(<TenantProfileEditor />);
  fireEvent.click(screen.getByText('common.save').closest('button') as HTMLElement);
  return container;
};
const answered = (status: number, error: string) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { error } } });

describe('TenantProfileEditor failure', () => {
  it('shows the reason the server gives when it refuses the change', async () => {
    patch.mockRejectedValue(answered(422, 'The tax id is not valid'));
    save();
    expect(await screen.findByText('settings.profile_update_failed. The tax id is not valid')).toBeTruthy();
  });

  it('does not show what a failing server says', async () => {
    patch.mockRejectedValue(answered(500, 'psycopg2.errors.UndefinedColumn: tenants.nif'));
    const container = save();
    expect(await screen.findByText('settings.profile_update_failed. failure.unavailable')).toBeTruthy();
    expect(container.textContent).not.toMatch(/psycopg2|UndefinedColumn|status code/);
  });
});
