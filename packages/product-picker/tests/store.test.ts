import { describe, expect, it, vi } from 'vitest';
import { CatalogueStore, RECHECK_MS } from '../src';
import { compact } from './helpers';

const A = compact([['1', 'A']], 'v1');
const B = compact([['1', 'A'], ['2', 'B']], 'v2');
const cover = (version: string) => ({ version, cultivo_reconocido: true, autorizados: ['1'], dudosos: [] });

function setup({ server = A as unknown, kept = undefined as unknown, coverage = cover('v1') as unknown } = {}) {
  const at = { server, kept, coverage, down: false, now: 0 };
  const source = {
    catalogue: vi.fn(async (version: string | null) => {
      if (at.down) throw new Error('down');
      const s = at.server as typeof A;
      return version === s.version ? { formato: 1, version, sin_cambios: true } : s;
    }),
    coverage: vi.fn(async () => { if (at.down) throw new Error('down'); return at.coverage; }),
  };
  const storage = { read: vi.fn(async () => at.kept), write: vi.fn(async (b: unknown) => { at.kept = b; }) };
  return { at, source, storage, store: new CatalogueStore(source, storage, () => at.now) };
}

describe('the catalogue of the device', () => {
  it('is downloaded once, kept, and only its version is asked for next time', async () => {
    const { at, source, storage, store } = setup();
    await Promise.all([store.load(), store.load()]);
    await store.load();
    expect(source.catalogue.mock.calls).toEqual([[null]]);
    expect(store.getState()).toMatchObject({ status: 'ready', old: false, catalogue: { version: 'v1' } });
    expect(at.kept).toBe(A);
    const next = new CatalogueStore(source, storage, () => 0);
    await next.load();
    expect(source.catalogue.mock.calls[1]).toEqual(['v1']);
    expect(storage.write).toHaveBeenCalledTimes(1);
    expect(next.getState()).toMatchObject({ status: 'ready', old: false });
  });

  it('is asked for again after a while, and replaced when it changed', async () => {
    const { at, store } = setup();
    await store.load();
    Object.assign(at, { server: B, now: RECHECK_MS - 1 });
    await store.load();
    expect(store.getState().catalogue?.version).toBe('v1');
    at.now = RECHECK_MS;
    await store.load();
    expect(store.getState().catalogue?.products).toHaveLength(2);
  });

  it('without the server the copy is used, and said to be old', async () => {
    const { at, store } = setup({ kept: A });
    at.down = true;
    await store.load();
    expect(store.getState()).toMatchObject({ status: 'ready', old: true });
  });

  it('a failure without a copy is a failure, and trying again recovers', async () => {
    const { at, store } = setup();
    const seen: string[] = [];
    store.subscribe(() => seen.push(store.getState().status));
    at.down = true;
    await store.load();
    expect(store.getState()).toEqual({ status: 'failed', catalogue: null });
    at.down = false;
    await store.refresh();
    expect(seen).toEqual(['failed', 'loading', 'ready']);
  });

  it('an empty or odd answer is a failure and never replaces the copy', async () => {
    const { at, storage, store } = setup({ kept: A });
    at.server = { ...compact([]), version: 'v2' };
    await store.load();
    expect(store.getState()).toMatchObject({ status: 'ready', old: true, catalogue: { version: 'v1' } });
    expect(storage.write).not.toHaveBeenCalled();
  });

  it('works when the device keeps nothing', async () => {
    const { storage, store } = setup();
    storage.read.mockRejectedValue(new Error('off'));
    storage.write.mockRejectedValue(new Error('off'));
    await store.load();
    expect(store.getState()).toMatchObject({ status: 'ready', old: false });
  });
});

describe('the products of a crop', () => {
  it('of a newer catalogue bring the newer catalogue: versions are never mixed', async () => {
    const { at, store } = setup();
    await store.load();
    Object.assign(at, { server: B, coverage: cover('v2') });
    expect(await store.coverage('c')).toMatchObject({ status: 'ready', coverage: { version: 'v2' } });
    expect(store.getState().catalogue?.version).toBe('v2');
  });

  it('read just before a load are read again', async () => {
    const { source, store } = setup({ server: B });
    source.coverage.mockResolvedValueOnce(cover('v1')).mockResolvedValueOnce(cover('v2'));
    expect(await store.coverage('c')).toMatchObject({ status: 'ready', coverage: { version: 'v2' } });
  });

  it('that never agree with the catalogue, or cannot be read, are a failure', async () => {
    const { at, store } = setup({ coverage: cover('v9') });
    expect(await store.coverage('c')).toEqual({ status: 'failed', coverage: null });
    at.coverage = { error: 'x' };
    expect(await store.coverage('c')).toEqual({ status: 'failed', coverage: null });
  });

  it('a crop the register does not know is said, not taken as one without products', async () => {
    const { store } = setup({ coverage: { version: null, cultivo_reconocido: false, autorizados: [], dudosos: [] } });
    expect(await store.coverage('c')).toMatchObject({ status: 'cropUnknown' });
  });
});
