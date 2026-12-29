/** A new deployment while the app is open: one notice, through the translations. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

const info = vi.hoisted(() => vi.fn());
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({ info }) }));
vi.mock('@/utils/logger', () => ({ logger: { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() } }));
vi.mock('i18next', () => ({ default: { t: (key: string, options?: { ns?: string }) => `${options?.ns}:${key}` } }));

import { useVersionCheck } from '../useVersionCheck';

describe('useVersionCheck', () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

  it('announces a new version with a translated text, once', async () => {
    const builds = ['2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z', '2026-01-03T00:00:00Z'];
    let call = 0;
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ buildTime: builds[Math.min(call++, 2)] }) })));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderHook(() => useVersionCheck());
    await waitFor(() => expect(call).toBe(1));
    expect(info).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(60_000);
    await waitFor(() => expect(info).toHaveBeenCalledTimes(1));
    expect(info).toHaveBeenCalledWith('common:version_check.new_version', 0);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(info).toHaveBeenCalledTimes(1);
  });
});
