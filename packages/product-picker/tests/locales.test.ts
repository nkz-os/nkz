import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';
import { productPickerLocales } from '../src';

const keys = (o: object, at = ''): string[] => Object.entries(o).flatMap(([k, v]) => (typeof v === 'string' ? [`${at}${k}`] : keys(v, `${at}${k}.`)));

it('both languages hold the same keys and parameters, and every key the field names', () => {
  const { es, en } = productPickerLocales;
  expect(keys(en)).toEqual(keys(es));
  const at = (o: object, key: string) => key.split('.').reduce((n: any, k) => n[k], o) as string;
  for (const key of keys(es)) expect(at(en, key).match(/{{\w+}}/g) ?? [], key).toEqual(at(es, key).match(/{{\w+}}/g) ?? []);
  const source = readFileSync(new URL('../src/react/ProductPicker.tsx', import.meta.url), 'utf8');
  const named = [...source.matchAll(/'productPicker\.([\w.]+)'/g)].map((m) => m[1]!);
  expect(named.length).toBeGreaterThan(10);
  for (const key of named) expect(keys(es)).toContain(key);
});
