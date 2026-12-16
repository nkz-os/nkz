/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

import { readCompact, readCoverage, type Catalogue, type Coverage } from './catalogue';

/** Where the device keeps the catalogue: IndexedDB on the web, a file in the app. Public data only. */
export interface CatalogueStorage {
  read(): Promise<unknown>;
  write(body: unknown): Promise<void>;
}

export interface CatalogueSource {
  /** The compact catalogue; `version` is the one the device has. Rejects when it cannot be read. */
  catalogue(version: string | null): Promise<unknown>;
  coverage(crop: string): Promise<unknown>;
}

export type CatalogueState =
  | { status: 'loading'; catalogue: null }
  | { status: 'failed'; catalogue: null }
  /** `old`: the copy of the device, which could not be compared with the server's. */
  | { status: 'ready'; catalogue: Catalogue; old: boolean };

export type CoverageState =
  | { status: 'none' | 'loading' | 'failed'; coverage: null }
  | { status: 'ready' | 'cropUnknown'; coverage: Coverage };

const LOADING: CatalogueState = { status: 'loading', catalogue: null };
/** A page left open asks again whether the catalogue has changed after this long. */
export const RECHECK_MS = 12 * 60 * 60 * 1000;

/** One catalogue per page or app: loaded once, shared by every field, searched without the network. */
export class CatalogueStore {
  private state: CatalogueState = LOADING;
  private listeners = new Set<() => void>();
  private running: Promise<void> | null = null;
  private checkedAt: number | null = null;

  constructor(private source: CatalogueSource, private storage: CatalogueStorage, private now: () => number = Date.now) {}

  getState = (): CatalogueState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private set(state: CatalogueState): void {
    this.state = state;
    this.listeners.forEach((l) => l());
  }

  /** Loads the catalogue unless a recent one is there. Never rejects: a failure is a state. */
  load = (): Promise<void> => {
    const fresh = this.state.status === 'ready' && !this.state.old && this.checkedAt !== null && this.now() - this.checkedAt < RECHECK_MS;
    return fresh ? Promise.resolve() : this.refresh();
  };

  /** Asks the server now, whatever there is. */
  refresh = (): Promise<void> => {
    this.running ??= this.run().finally(() => { this.running = null; });
    return this.running;
  };

  private async run(): Promise<void> {
    if (this.state.status === 'failed') this.set(LOADING);
    if (!this.state.catalogue) {
      const copy = await this.stored();
      if (copy) this.set({ status: 'ready', catalogue: copy, old: false });
    }
    const have = this.state.catalogue;
    try {
      let body = await this.source.catalogue(have?.version ?? null);
      let answer = readCompact(body);
      if (answer.unchanged && answer.version !== have?.version) {
        // «Not changed» about a version this device does not have: ask for the whole of it.
        body = await this.source.catalogue(null);
        answer = readCompact(body);
      }
      this.checkedAt = this.now();
      if (answer.unchanged) {
        if (!have) throw new Error('unchanged answer without a copy');
        this.set({ status: 'ready', catalogue: have, old: false });
        return;
      }
      this.set({ status: 'ready', catalogue: answer.catalogue, old: false });
      await this.storage.write(body).catch(() => undefined); // not kept: it is downloaded again next time
    } catch {
      this.set(have ? { status: 'ready', catalogue: have, old: true } : { status: 'failed', catalogue: null });
    }
  }

  private async stored(): Promise<Catalogue | null> {
    try {
      const answer = readCompact(await this.storage.read());
      return answer.unchanged ? null : answer.catalogue;
    } catch {
      return null; // nothing kept, or of another format
    }
  }

  /**
   * The products authorised for a crop, from the same catalogue version as the copy of the device: when they differ
   * (a load between both requests) the catalogue is asked for again. Two versions are never mixed.
   */
  coverage = async (crop: string): Promise<CoverageState> => {
    try {
      let coverage = readCoverage(await this.source.coverage(crop));
      if (!coverage.cropKnown) return { status: 'cropUnknown', coverage };
      await this.load();
      if (coverage.version !== this.state.catalogue?.version) {
        await this.refresh();
        if (coverage.version !== this.state.catalogue?.version) coverage = readCoverage(await this.source.coverage(crop));
      }
      return coverage.version === this.state.catalogue?.version ? { status: 'ready', coverage } : { status: 'failed', coverage: null };
    } catch {
      return { status: 'failed', coverage: null };
    }
  };
}
