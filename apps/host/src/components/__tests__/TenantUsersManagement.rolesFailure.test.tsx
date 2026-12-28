/** Tenant users: a refused role change is read inside the edit form, which stays open. */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';

const { api } = vi.hoisted(() => ({
  api: { get: vi.fn(), put: vi.fn(), getTenantUsers: vi.fn() },
}));
vi.mock('@/services/api', () => ({ default: api }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn(), debug: vi.fn(), log: vi.fn() } }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key, language: 'en' }) }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/context/ConfirmContext', () => ({ useConfirm: () => async () => true }));

import { TenantUsersManagement } from '../TenantUsersManagement';

const USERS = [{ id: 'u1', email: 'a@example.test', firstName: 'Ane', lastName: 'Demo', roles: ['Farmer'], username: 'ane', enabled: true }];

describe('TenantUsersManagement role change', () => {
  it('keeps the form open and says inside it why the change was refused', async () => {
    api.get.mockResolvedValue({ data: {} });
    api.getTenantUsers.mockResolvedValue({ users: USERS });
    api.put.mockRejectedValue(Object.assign(new Error('Request failed with status code 403'),
      { response: { status: 403, data: { error: 'TenantAdmin of the same tenant required' } } }));
    render(<TenantUsersManagement canManageUsers />);

    fireEvent.click(await screen.findByTitle('Edit roles'));
    fireEvent.click(screen.getByText('settings.save_changes'));

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toBe('admin.roles_update_error. failure.not_allowed');
    // Inside the form, which is still there with what was chosen.
    const form = screen.getByText('settings.save_changes').closest('div.fixed') as HTMLElement;
    expect(within(form).getByRole('alert')).toBe(alert);
    // One place only: the page behind does not repeat it.
    expect(screen.getAllByText('admin.roles_update_error. failure.not_allowed')).toHaveLength(1);
    expect(document.body.textContent).not.toMatch(/same tenant required|status code/);
  });
});
