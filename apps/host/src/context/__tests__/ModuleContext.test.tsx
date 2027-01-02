import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor, act } from '@testing-library/react';

// --- mocks -------------------------------------------------------------------

type AuthState = {
  isAuthenticated: boolean;
  isLoading?: boolean;
  sessionReady: boolean;
  tenantId: string;
  getToken: () => string | undefined;
};
let auth: AuthState;
vi.mock('@/context/KeycloakAuthContext', () => ({
  useAuth: () => auth,
}));

// Per-tenant /api/modules/me responses; a test can hold one back with a deferred.
const modulesMeCalls: string[] = [];
let modulesMe: (tenant: string) => Promise<unknown[]>;
vi.mock('@nekazari/sdk', () => ({
  NekazariClient: class {
    private tenant: () => string;
    constructor(opts: { getTenantId: () => string }) {
      this.tenant = opts.getTenantId;
    }
    async get(path: string) {
      if (path === '/api/modules/me') {
        modulesMeCalls.push(this.tenant());
        return modulesMe(this.tenant());
      }
      return {};
    }
  },
}));

vi.mock('@module-federation/runtime', () => ({
  registerRemotes: vi.fn(),
  loadRemote: vi.fn(async () => ({
    default: { slots: { 'layer-toggle': [{ id: 'lidar-toggle', component: 'T', priority: 1 }] } },
  })),
}));

vi.mock('@nekazari/module-kit', () => ({
  toNKZRegistration: (def: { slots?: unknown }) => ({ viewerSlots: def.slots }),
}));

vi.mock('@/config/environment', () => ({
  getConfig: () => ({ api: { baseUrl: 'http://api.test' } }),
}));

vi.mock('@/modules/registry', () => ({ LOCAL_MODULE_REGISTRY: {} }));

import { ModuleProvider, useModules } from '../ModuleContext';
import { loadRemote } from '@module-federation/runtime';

const remote = (id: string) => ({
  id,
  name: id,
  displayName: id,
  routePath: `/${id}`,
  remoteEntry: `/modules/${id}/mf-manifest.json`,
});

const wrapper = ({ children }: { children: React.ReactNode }) => (
  <ModuleProvider>{children}</ModuleProvider>
);

beforeEach(() => {
  modulesMeCalls.length = 0;
  modulesMe = async () => [remote('lidar')];
  auth = {
    isAuthenticated: true,
    sessionReady: true,
    tenantId: 'tenant-a',
    getToken: () => 'tok',
  };
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, headers: new Headers() })));
});

// --- tests -------------------------------------------------------------------

describe('ModuleProvider', () => {
  it('does not refetch on unrelated auth re-renders and keeps preloaded slots', async () => {
    const { result, rerender } = renderHook(() => useModules(), { wrapper });
    await waitFor(() => expect(result.current.modules[0]?.viewerSlots).toBeDefined());

    auth = { ...auth, getToken: () => 'tok' }; // new identity, as AuthProvider does
    rerender();
    await act(async () => {});

    expect(modulesMeCalls).toEqual(['tenant-a']);
    expect(result.current.modules[0].viewerSlots).toBeDefined();
  });

  it('tells a list it could not read from an empty one, and recovers on the next read', async () => {
    modulesMe = async () => { throw new Error('503'); };
    const { result } = renderHook(() => useModules(), { wrapper });
    await waitFor(() => expect(result.current.modulesReady).toBe(true));
    expect(result.current.modules).toEqual([]);
    expect(result.current.modulesUnknown).toBe(true);

    modulesMe = async () => [];
    await act(async () => { await result.current.refresh(); });
    expect(result.current.modules).toEqual([]);
    expect(result.current.modulesUnknown).toBe(false);
  });

  it('tries a module that was given up again when a person asks for a refresh', async () => {
    vi.useFakeTimers();
    const load = vi.mocked(loadRemote);
    const working = load.getMockImplementation()!;
    try {
      load.mockClear();
      load.mockRejectedValue(new Error('offline'));
      const { result } = renderHook(() => useModules(), { wrapper });
      // One step at a time: each failure renders before the next attempt is due.
      for (let i = 0; i < 6; i++) await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
      expect(load).toHaveBeenCalledTimes(3);

      load.mockImplementation(working);
      await act(async () => { await result.current.refresh(); });
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(load).toHaveBeenCalledTimes(4);
      expect(result.current.modules[0].viewerSlots).toBeDefined();
    } finally {
      load.mockImplementation(working);
      vi.useRealTimers();
    }
  });

  it('refetches once the session cookie is ready', async () => {
    auth = { ...auth, sessionReady: false };
    const { rerender } = renderHook(() => useModules(), { wrapper });
    await waitFor(() => expect(modulesMeCalls.length).toBe(1));

    auth = { ...auth, sessionReady: true };
    rerender();
    await waitFor(() => expect(modulesMeCalls.length).toBe(2));
  });

  it('keeps valid label/description translations and drops malformed ones', async () => {
    modulesMe = async () => [
      {
        ...remote('lidar'),
        labelI18n: { es: 'LiDAR es', en: 'LiDAR en', fr: 3 },
        descriptionI18n: ['not', 'a', 'map'],
      },
      { ...remote('soil'), labelI18n: 'oops' },
    ];
    const { result } = renderHook(() => useModules(), { wrapper });
    await waitFor(() => expect(result.current.modules.length).toBe(2));

    const lidar = result.current.modules.find((m) => m.id === 'lidar')!;
    expect(lidar.labelI18n).toEqual({ es: 'LiDAR es', en: 'LiDAR en' });
    expect(lidar.descriptionI18n).toBeUndefined();
    expect(result.current.modules.find((m) => m.id === 'soil')!.labelI18n).toBeUndefined();
  });

  it('ignores a stale load that resolves after a newer one', async () => {
    let releaseStale: (v: unknown[]) => void = () => {};
    modulesMe = (tenant) =>
      tenant === 'master'
        ? new Promise((resolve) => { releaseStale = resolve; })
        : Promise.resolve([remote('lidar')]);
    auth = { ...auth, tenantId: 'master' };
    const { result, rerender } = renderHook(() => useModules(), { wrapper });
    await waitFor(() => expect(modulesMeCalls).toEqual(['master']));

    auth = { ...auth, tenantId: 'tenant-a' };
    rerender();
    await waitFor(() => expect(result.current.modules.map((m) => m.id)).toEqual(['lidar']));

    await act(async () => { releaseStale([remote('stale')]); });
    expect(result.current.modules.map((m) => m.id)).toEqual(['lidar']);
  });

  it('is not ready until the first module list arrives', async () => {
    let release: (v: unknown[]) => void = () => {};
    modulesMe = () => new Promise((resolve) => { release = resolve; });
    const { result } = renderHook(() => useModules(), { wrapper });
    await waitFor(() => expect(modulesMeCalls.length).toBe(1));
    expect(result.current.modulesReady).toBe(false);

    await act(async () => { release([remote('lidar')]); });
    expect(result.current.modulesReady).toBe(true);
    expect(result.current.modules.map((m) => m.id)).toEqual(['lidar']);
  });

  it('is not ready while auth is still resolving, ready once anonymous', async () => {
    auth = { ...auth, isAuthenticated: false, isLoading: true };
    const { result, rerender } = renderHook(() => useModules(), { wrapper });
    await act(async () => {});
    expect(result.current.modulesReady).toBe(false);

    auth = { ...auth, isLoading: false };
    rerender();
    expect(result.current.modulesReady).toBe(true);
    expect(modulesMeCalls).toEqual([]);
  });

  it('keeps the module list and readiness during a refetch', async () => {
    auth = { ...auth, sessionReady: false };
    const { result, rerender } = renderHook(() => useModules(), { wrapper });
    await waitFor(() => expect(result.current.modulesReady).toBe(true));

    let release: (v: unknown[]) => void = () => {};
    modulesMe = () => new Promise((resolve) => { release = resolve; });
    auth = { ...auth, sessionReady: true };
    rerender();
    await waitFor(() => expect(result.current.isLoading).toBe(true));
    expect(result.current.modulesReady).toBe(true);
    expect(result.current.modules.map((m) => m.id)).toEqual(['lidar']);

    await act(async () => { release([remote('lidar')]); });
    expect(result.current.isLoading).toBe(false);
  });
});
