import { readFileSync } from 'node:fs';
import { readCompact, type Catalogue, type Coverage } from '../src';

export const body = JSON.parse(readFileSync(new URL('../fixtures/catalogue.json', import.meta.url), 'utf8'));

export function load(b: unknown = body): Catalogue {
  const answer = readCompact(b);
  if (answer.unchanged) throw new Error('not a catalogue');
  return answer.catalogue;
}

/** A small catalogue from rows [number, name, state?]. */
export const small = (rows: [string, string, string?][], version = 'v1'): Catalogue => load(compact(rows, version));

export const compact = (rows: [string, string, string?][], version = 'v1') => ({
  formato: 1, version, fecha_mapa: '2026-12-11', fuente: 'MAPA',
  productos: rows.map(([n, name, state]) => [n, name, null, state ?? 'autorizado', null, null]),
});

export const coverage = (version: string, authorised: string[], doubtful: string[] = []): Coverage =>
  ({ version, cropKnown: true, authorised: new Set(authorised), doubtful: new Set(doubtful) });
