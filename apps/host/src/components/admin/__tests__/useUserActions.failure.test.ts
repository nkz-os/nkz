/** useUserActions: a failed action is worded in the user's language, without the text it carried. */
import { describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';

const { api } = vi.hoisted(() => ({ api: { delete: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn() } }));
vi.mock('@/services/api', () => ({ default: api }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/context/ConfirmContext', () => ({ useConfirm: () => async () => true }));

import { useUserActions } from '../useUserActions';

const failing = Object.assign(new Error('Request failed with status code 500'),
  { response: { status: 500, data: { error: 'Keycloak admin API: 502 from realm nekazari' } } });

describe('useUserActions failure', () => {
  it('words a failed deletion without what the server said', async () => {
    api.delete.mockRejectedValue(failing);
    const { result } = renderHook(() => useUserActions({ apiBase: 'tenant' }));

    let done: boolean | undefined;
    await act(async () => { done = await result.current.deleteUser('u1', 'a@example.test'); });

    expect(done).toBe(false);
    expect(result.current.error).toBe('admin.user_delete_error. failure.unavailable');
  });

  it('words a failed role change without what the server said', async () => {
    for (const call of [api.post, api.put, api.patch]) call.mockRejectedValue(failing);
    const { result } = renderHook(() => useUserActions({ apiBase: 'tenant' }));

    await act(async () => { await result.current.updateRoles('u1', ['Farmer']); });

    expect(result.current.error).toBe('admin.roles_update_error. failure.unavailable');
  });
});
