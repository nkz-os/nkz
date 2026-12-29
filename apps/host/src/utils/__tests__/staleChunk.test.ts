import { describe, expect, it, vi } from 'vitest';
import { isOwnChunkFailure, reloadOnceForStaleChunk, RELOAD_WINDOW_MS } from '../staleChunk';

const ORIGIN = 'https://app.example.test';
const store = (initial: Record<string, string> = {}) => {
  const data = { ...initial };
  return { data, getItem: (k: string) => data[k] ?? null, setItem: (k: string, v: string) => { data[k] = v; } };
};

describe('isOwnChunkFailure', () => {
  it.each([
    `Failed to fetch dynamically imported module: ${ORIGIN}/assets/Sensors-abc123.js`,
    `error loading dynamically imported module: ${ORIGIN}/assets/Sensors-abc123.js`,
    'Importing a module script failed.',
    'Unable to preload CSS for /assets/Sensors-abc123.css',
  ])('recognises a failed load of a host file: %s', (message) => {
    expect(isOwnChunkFailure(new Error(message), ORIGIN)).toBe(true);
    expect(isOwnChunkFailure(message, ORIGIN)).toBe(true);
  });

  it.each([
    `Failed to fetch dynamically imported module: ${ORIGIN}/modules/acme/remoteEntry.js`,
    'Failed to fetch dynamically imported module: https://other.example.test/assets/x.js',
    'Unable to preload CSS for /modules/acme/style.css',
    'Failed to fetch',
    "Cannot read properties of undefined (reading 'map')",
  ])('leaves alone a remote module, another origin and any other error: %s', (message) => {
    expect(isOwnChunkFailure(new Error(message), ORIGIN)).toBe(false);
  });

  it('leaves alone what is not an error', () => {
    expect(isOwnChunkFailure(undefined, ORIGIN)).toBe(false);
    expect(isOwnChunkFailure({ message: 'dynamically imported module' }, ORIGIN)).toBe(false);
  });
});

describe('reloadOnceForStaleChunk', () => {
  const NOW = 1_800_000_000_000;

  it('reloads the first time and remembers when', () => {
    const storage = store(); const reload = vi.fn();
    expect(reloadOnceForStaleChunk(NOW, storage, reload)).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(Object.values(storage.data)).toEqual([String(NOW)]);
  });

  it('does not reload again inside the window: no loop when the file really is missing', () => {
    const storage = store(); const reload = vi.fn();
    reloadOnceForStaleChunk(NOW, storage, reload);
    expect(reloadOnceForStaleChunk(NOW + 1_000, storage, reload)).toBe(false);
    expect(reloadOnceForStaleChunk(NOW + RELOAD_WINDOW_MS - 1, storage, reload)).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('reloads again once the window has passed (a later release)', () => {
    const storage = store(); const reload = vi.fn();
    reloadOnceForStaleChunk(NOW, storage, reload);
    expect(reloadOnceForStaleChunk(NOW + RELOAD_WINDOW_MS, storage, reload)).toBe(true);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it('never reloads when it cannot keep the mark', () => {
    const reload = vi.fn();
    expect(reloadOnceForStaleChunk(NOW, null, reload)).toBe(false);
    const broken = { getItem: () => null, setItem: () => { throw new Error('quota'); } };
    expect(reloadOnceForStaleChunk(NOW, broken, reload)).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });
});
