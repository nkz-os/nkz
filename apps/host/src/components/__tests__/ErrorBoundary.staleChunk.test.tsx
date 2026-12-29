/** A page of the host that cannot be loaded: one reload; if it already reloaded, a plain notice. Other errors are untouched. */
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

const { reloadOnce } = vi.hoisted(() => ({ reloadOnce: vi.fn() }));
vi.mock('@/utils/staleChunk', async (original) => ({
  ...(await original<typeof import('@/utils/staleChunk')>()),
  reloadOnceForStaleChunk: () => reloadOnce(),
}));
vi.mock('@/utils/logger', () => ({ logger: { debug: vi.fn(), info: vi.fn(), warn: vi.fn(), error: vi.fn() } }));
vi.mock('i18next', () => ({ default: { t: (key: string) => key } }));
vi.mock('../error/ServerError', () => ({ ServerError: () => <p>generic error page</p> }));

import { ErrorBoundary } from '../ErrorBoundary';

const Boom: React.FC<{ message: string }> = ({ message }) => { throw new Error(message); };
const CHUNK = `Failed to fetch dynamically imported module: ${window.location.origin}/assets/Sensors-abc123.js`;
const REMOTE = `Failed to fetch dynamically imported module: ${window.location.origin}/modules/acme/remoteEntry.js`;

describe('ErrorBoundary and a host page that cannot be loaded', () => {
  let errors: ReturnType<typeof vi.spyOn>;
  beforeEach(() => { reloadOnce.mockReset(); errors = vi.spyOn(console, 'error').mockImplementation(() => {}); });
  afterEach(() => { cleanup(); errors.mockRestore(); });

  it('asks for the one reload', () => {
    reloadOnce.mockReturnValue(true);
    render(<ErrorBoundary><Boom message={CHUNK} /></ErrorBoundary>);
    expect(reloadOnce).toHaveBeenCalled();
    expect(screen.queryByText('generic error page')).toBeNull();
  });

  it('shows the notice with a reload button when it already reloaded, even under a custom fallback', () => {
    reloadOnce.mockReturnValue(false);
    render(<ErrorBoundary fallback={<p>diagnostic fallback</p>}><Boom message={CHUNK} /></ErrorBoundary>);
    expect(screen.getByRole('alert')).toHaveTextContent('error_pages.page_load_title');
    expect(screen.getByRole('button', { name: 'error_pages.page_load_reload' })).toBeTruthy();
    expect(screen.queryByText('diagnostic fallback')).toBeNull();
  });

  it.each([
    ['a remote module', REMOTE],
    ['any other error', "Cannot read properties of undefined (reading 'map')"],
  ])('does nothing new for %s', (_what, message) => {
    render(<ErrorBoundary><Boom message={message} /></ErrorBoundary>);
    expect(reloadOnce).not.toHaveBeenCalled();
    expect(screen.getByText('generic error page')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
    cleanup();
    render(<ErrorBoundary fallback={<p>diagnostic fallback</p>}><Boom message={message} /></ErrorBoundary>);
    expect(screen.getByText('diagnostic fallback')).toBeTruthy();
  });
});
