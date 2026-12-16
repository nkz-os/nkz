/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

import type { CatalogueStorage } from '../store';

const DB = 'nkz-product-picker';
const STORE = 'catalogue';
const KEY = 'compact';

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error('indexedDB blocked'));
  });
}

async function run<T>(mode: IDBTransactionMode, act: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open();
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const request = act(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(request.result);
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

/** The browser's copy of the public catalogue. Where IndexedDB is off (private windows) it rejects: no copy is kept. */
export const browserStorage: CatalogueStorage = {
  read: () => run('readonly', (s) => s.get(KEY)),
  write: async (body) => { await run('readwrite', (s) => s.put(body, KEY)); },
};
