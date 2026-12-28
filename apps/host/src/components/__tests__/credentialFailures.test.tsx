/** Credential screens: a failure is worded by the page; what the server answered is never shown. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

const { api } = vi.hoisted(() => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
const t = (key: string, params?: Record<string, unknown>) => (params?.service ? `${key}(${params.service})` : key);
vi.mock('@/services/api', () => ({ default: api }));
const { logged } = vi.hoisted(() => ({ logged: vi.fn() }));
vi.mock('@/utils/logger', () => ({ logger: { error: logged, warn: vi.fn(), debug: vi.fn(), log: vi.fn() } }));
vi.mock('@nekazari/sdk', () => ({ useTranslation: () => ({ t }) }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t, language: 'en' }) }));
vi.mock('@/context/ConfirmContext', () => ({ useConfirm: () => vi.fn().mockResolvedValue(false) }));
vi.mock('@/context/KeycloakAuthContext', () => ({
  useAuth: () => ({ user: { roles: ['PlatformAdmin', 'TenantAdmin'] }, tenantId: 'test-tenant', getToken: () => 'test-token' }),
}));

import { PlatformApiCredentials } from '../PlatformApiCredentials';
import { ExternalApiCredentials } from '../ExternalApiCredentials';
import { CopernicusCredentials } from '../CopernicusCredentials';

const answered = (status: number, data: unknown) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } });
const INTERNAL = /invalid_client|demo-user|upstream|status code|Traceback/;

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: {} });
});

describe('PlatformApiCredentials failures', () => {
  async function save(error: unknown) {
    api.post.mockRejectedValue(error);
    render(<PlatformApiCredentials />);
    fireEvent.change(await screen.findByPlaceholderText('Tu Client ID de Copernicus CDSE'), { target: { value: 'demo-id' } });
    fireEvent.change(screen.getByPlaceholderText('Tu Client Secret'), { target: { value: 'demo-secret' } });
    fireEvent.click(screen.getAllByText('Guardar Credenciales')[0]);
  }

  it('a refused save asks to check the credentials, without the words of the server', async () => {
    await save(answered(400, { error: 'CDSE answered invalid_client for demo-user' }));
    expect(await screen.findByText('admin.credentials_save_error(Copernicus CDSE). admin.credentials_incomplete')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(INTERNAL);
    // The log gets the kind of failure, never the error object with what was sent.
    expect(logged.mock.calls.flat().every((v) => typeof v === 'string')).toBe(true);
  });

  it('a save the server could not serve reads as unavailable', async () => {
    await save(answered(502, { error: 'upstream connect error' }));
    expect(await screen.findByText('admin.credentials_save_error(Copernicus CDSE). failure.unavailable')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(INTERNAL);
  });

  it('a failed load is worded; a 404 stays silent', async () => {
    api.get.mockRejectedValue(answered(500, { error: 'Traceback (most recent call last)' }));
    const first = render(<PlatformApiCredentials />);
    expect(await screen.findByText('admin.credentials_load_error. failure.unavailable')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(INTERNAL);
    first.unmount();

    api.get.mockRejectedValue(answered(404, { error: 'not configured' }));
    render(<PlatformApiCredentials />);
    await screen.findByPlaceholderText('Tu Client ID de Copernicus CDSE');
    expect(screen.queryByText(/admin\.credentials_load_error/)).toBeNull();
  });
});

describe('ExternalApiCredentials failures', () => {
  it('a failed load is worded without the words of the server', async () => {
    api.get.mockRejectedValue(answered(403, { error: 'role TenantAdmin of upstream realm required' }));
    render(<ExternalApiCredentials />);
    expect(await screen.findByText('admin.credentials_load_error. failure.not_allowed')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(INTERNAL);
  });
});

describe('ExternalApiCredentials repeated name', () => {
  it('says the name is taken, in the words of the page', async () => {
    api.get.mockResolvedValue({ data: { credentials: [] } });
    api.post.mockRejectedValue(answered(409, { error: 'Service name already exists in upstream table' }));
    render(<ExternalApiCredentials />);
    fireEvent.click(await screen.findByText('settings.external_apis.new_credential'));
    fireEvent.click(screen.getByText('Guardar'));
    expect(await screen.findByText('admin.credential_save_error. admin.credential_name_taken')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(INTERNAL);
    expect(logged.mock.calls.flat().every((v) => typeof v === 'string')).toBe(true);
  });
});

describe('CopernicusCredentials failures', () => {
  it('a refused save asks to check the credentials, without the words of the server', async () => {
    api.get.mockImplementation((url: string) => Promise.resolve({
      data: url.includes('/config/usage') ? { used: 0, limit: null, remaining: null, period: '2026-07' }
        : url.includes('credentials-status') ? { available: false, source: null, message: '', client_id_preview: null }
          : { tenant_id: 'test-tenant', copernicus_client_id: null, copernicus_configured: false },
    }));
    api.put.mockRejectedValue(answered(422, { detail: 'CDSE answered invalid_client for demo-user' }));
    render(<CopernicusCredentials />);
    fireEvent.change(await screen.findByPlaceholderText('cdse-client-id-...'), { target: { value: 'demo-id' } });
    fireEvent.change(screen.getByPlaceholderText('settings.copernicus.secret_placeholder'), { target: { value: 'demo-secret' } });
    fireEvent.click(screen.getByText('settings.copernicus.save'));
    expect(await screen.findByText('settings.copernicus.errors.save. admin.credentials_incomplete')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(INTERNAL);
    expect(logged.mock.calls.flat().every((v) => typeof v === 'string')).toBe(true);
  });
});
