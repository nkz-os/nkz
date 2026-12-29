/** Opening a public page without a session shows that page: no silent session check, no "session expired". */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';

const { init, created } = vi.hoisted(() => ({ init: vi.fn(), created: vi.fn() }));
vi.mock('keycloak-js', () => ({
  default: class {
    constructor(config: unknown) { created(config); }
    init = init;
  },
}));
vi.mock('@/config/environment', () => ({
  getConfig: () => ({ keycloak: { url: 'http://idp.test/auth', realm: 'realm', clientId: 'client' } }),
}));
vi.mock('@/utils/logger', () => ({ logger: { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() } }));
vi.mock('@/services/api', () => ({
  api: { setSession: vi.fn(() => Promise.resolve()), clearSession: vi.fn(() => Promise.resolve()) },
  setKeycloakRef: vi.fn(),
}));

import { AuthProvider, PUBLIC_ROUTES, isPublicPath, useAuth } from '../KeycloakAuthContext';

const Probe = () => {
  const { isLoading, isAuthenticated } = useAuth();
  return <p>{isLoading ? 'loading' : isAuthenticated ? 'in' : 'out'}</p>;
};
const open = (url: string) => {
  window.history.replaceState({}, '', url);
  render(<AuthProvider><Probe /></AuthProvider>);
};
/** jsdom cannot leave the page: it reports each attempt on its own console instead (the instance vitest's jsdom environment exposes). */
const departures: string[] = [];
const onJsdomError = (error: Error) => { if (/navigation/.test(error.message)) departures.push(error.message); };
const virtualConsole = (globalThis as unknown as { jsdom: { virtualConsole: Record<'on' | 'off', (event: string, listener: (error: Error) => void) => void> } }).jsdom.virtualConsole;

describe('AuthProvider on public pages', () => {
  beforeEach(() => {
    init.mockReset(); created.mockReset();
    init.mockResolvedValue(false);
    departures.length = 0;
    virtualConsole.on('jsdomError', onJsdomError);
  });
  afterEach(() => { cleanup(); virtualConsole.off('jsdomError', onJsdomError); window.history.replaceState({}, '', '/'); });

  it('counts the sign-up page among them', () => {
    expect(PUBLIC_ROUTES).toEqual(expect.arrayContaining(['/', '/login', '/activate', '/register', '/forgot-password']));
  });

  it('tells public paths from private ones, whatever the trailing slash', () => {
    for (const path of ['/', '/register', '/register/', '/activate/', '/login/']) expect(isPublicPath(path)).toBe(true);
    for (const path of ['/dashboard', '/dashboard/', '/registered', '/register/x']) expect(isPublicPath(path)).toBe(false);
  });

  it.each(['/register', '/register/', '/activate', '/activate/'])('opens %s directly without checking for a session', async (path) => {
    open(path);
    expect(await screen.findByText('out')).toBeTruthy();
    expect(created).not.toHaveBeenCalled();
    expect(init).not.toHaveBeenCalled();
    expect(window.location.pathname).toBe(path);
  });

  it('stays on the sign-up page when it is reloaded with a refused session check in the address', async () => {
    open('/register#error=login_required&state=abc');
    expect(await screen.findByText('out')).toBeTruthy();
    expect(window.location.pathname).toBe('/register');
    expect(window.location.hash).toBe('');
    expect(init).not.toHaveBeenCalled();
    expect(departures).toHaveLength(0);
  });

  it('still checks for a session on a private page', async () => {
    open('/dashboard');
    await waitFor(() => expect(init).toHaveBeenCalledWith(expect.objectContaining({ onLoad: 'check-sso' })));
    expect(await screen.findByText('out')).toBeTruthy();
  });

  it('still leaves a private page for the sign-in page when the session check was refused', async () => {
    open('/dashboard#error=login_required&state=abc');
    await waitFor(() => expect(departures).toHaveLength(1));
    expect(init).not.toHaveBeenCalled();
  });
});
