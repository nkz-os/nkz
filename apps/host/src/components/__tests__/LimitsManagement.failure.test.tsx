/** LimitsManagement: a failed load is worded in the user's language, without the text it carried. */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/services/api', () => ({ default: { get } }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn(), debug: vi.fn(), log: vi.fn() } }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));
const { session } = vi.hoisted(() => ({ session: { user: { tenant_id: 'acme', tenantId: 'acme' } } }));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => session }));

import { LimitsManagement } from '../LimitsManagement';

describe('LimitsManagement failure', () => {
  it.each([
    [Object.assign(new Error('Request failed with status code 500'), { response: { status: 500, data: { error: 'relation tenant_limits does not exist' } } }), 'failure.unavailable'],
    [Object.assign(new Error('Request failed with status code 403'), { response: { status: 403, data: { error: 'PlatformAdmin required' } } }), 'failure.not_allowed'],
  ])('%s', async (failure, reason) => {
    get.mockRejectedValue(failure);
    const { container } = render(<LimitsManagement />);

    expect(await screen.findByText(`admin.limits_load_error. ${reason}`)).toBeTruthy();
    expect(container.textContent).not.toMatch(/tenant_limits|PlatformAdmin|status code/);
  });
});
