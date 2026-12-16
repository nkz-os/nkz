/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

import { entryOf, fold, numberQuery, productOfName, type Catalogue, type Coverage, type Entry, type Product, type UsedProduct } from './catalogue';

export const MIN_QUERY = 2;
export const MAX_ROWS = 20;
export const MAX_SIMILAR = 10;
/** A word this long may have one letter wrong. */
const MIN_FUZZY = 4;
/** Digits this long also find the numbers that start with them. */
const MIN_NUMBER_PREFIX = 3;

/**
 * Where a product stands, in the order shown. It repeats what the register and the crop rules say; the verdict on
 * a treatment is the server's.
 * - number: the registry number typed, whatever its state
 * - used: used before by the holding
 * - crop / doubtful / unlisted: authorised, and how it stands for the crop chosen
 * - authorised: authorised, with no crop to compare with
 * - retired: cancelled, suspended or any other state
 * - similar: one letter away from what was typed; never chosen on its own
 */
export type Group = 'number' | 'used' | 'crop' | 'doubtful' | 'unlisted' | 'authorised' | 'retired' | 'similar';

const ORDER: Group[] = ['number', 'used', 'crop', 'doubtful', 'unlisted', 'authorised', 'retired', 'similar'];

export interface SearchInput {
  catalogue: Catalogue;
  query: string;
  used?: UsedProduct[];
  /** Ignored unless it comes from this same catalogue version: two versions are never mixed. */
  coverage?: Coverage | null;
}

export interface Found {
  groups: { group: Group; products: Product[] }[];
  /** Products found, also those beyond the rows given. */
  total: number;
  shown: number;
}

const NOTHING: Found = { groups: [], total: 0, shown: 0 };

/** Whether one change (a letter wrong, missing, extra, or two swapped) turns `typed` into the start of `word`. */
export function startsWithinOne(typed: string, word: string): boolean {
  const n = typed.length;
  let i = 0;
  while (i < n && i < word.length && typed[i] === word[i]) i += 1;
  if (i === n) return true;
  return rest(typed, i + 1, word, i + 1) || rest(typed, i, word, i + 1) || rest(typed, i + 1, word, i)
    || (i + 1 < n && typed[i] === word[i + 1] && typed[i + 1] === word[i] && rest(typed, i + 2, word, i + 2));
}

/** Whether `typed` from `from` is what `word` holds at `at`, without cutting strings: it runs thousands of times a key. */
function rest(typed: string, from: number, word: string, at: number): boolean {
  if (word.length - at < typed.length - from) return false;
  for (let k = from; k < typed.length; k += 1) if (typed[k] !== word[at + k - from]) return false;
  return true;
}

interface Token { text: string; /** Its digits, when it may start a registry number. */ number: string | null; fuzzy: boolean }

const tokenOf = (text: string): Token => ({
  text,
  number: /^\d+$/.test(text) && text.length >= MIN_NUMBER_PREFIX ? text.replace(/^0+/, '') || null : null,
  fuzzy: text.length >= MIN_FUZZY && !/\d/.test(text),
});

/** How well a word typed matches a product (lower is better), or null. */
function exactRank({ text, number }: Token, e: Entry): number | null {
  if (e.joined.includes(text)) return e.words.some((w) => w.startsWith(text)) ? 1 : 2;
  if (number && e.digits.startsWith(number)) return 3;
  if (e.substanceJoined.includes(text)) return e.substanceWords.some((w) => w.startsWith(text)) ? 4 : 5;
  return null;
}

const fuzzy = (token: Token, e: Entry): boolean => token.fuzzy
  && (e.words.some((w) => startsWithinOne(token.text, w)) || e.substanceWords.some((w) => startsWithinOne(token.text, w)));

const SIMILAR = 100;

function rank(tokens: Token[], joined: string, e: Entry): number | null {
  if (e.joined.startsWith(joined)) return 0;
  let worst = 0;
  for (const token of tokens) {
    const r = exactRank(token, e) ?? (fuzzy(token, e) ? SIMILAR : null);
    if (r === null) return null;
    worst = Math.max(worst, r);
  }
  return worst;
}

/** What the holding has used, as products of this catalogue: one without a number only when its name is one product's. */
export function usedProducts(catalogue: Catalogue, used: UsedProduct[]): Product[] {
  const out = new Map<string, Product>();
  for (const u of used) {
    const product = u.number
      ? catalogue.byNumber.get(u.number) ?? { number: u.number, name: u.name, substance: null, state: null, registeredOn: null, saleLimit: null }
      : productOfName(catalogue, u.name);
    if (product && !out.has(product.number)) out.set(product.number, product);
  }
  return [...out.values()];
}

function standing(product: Product, coverage: Coverage | null): Group {
  if (product.state !== 'autorizado') return 'retired';
  if (!coverage) return 'authorised';
  if (coverage.authorised.has(product.number)) return 'crop';
  return coverage.doubtful.has(product.number) ? 'doubtful' : 'unlisted';
}

/** The coverage the search may use: of a known crop and of this very catalogue. */
export function usableCoverage(catalogue: Catalogue, coverage: Coverage | null | undefined): Coverage | null {
  return coverage && coverage.cropKnown && coverage.version === catalogue.version ? coverage : null;
}

/** How an authorised product stands for the crop chosen: shown on its row even when it is listed as used. */
export function cropStanding(product: Product, catalogue: Catalogue, coverage: Coverage | null | undefined): Group {
  return standing(product, usableCoverage(catalogue, coverage));
}

export function search(input: SearchInput): Found {
  const { catalogue } = input;
  const used = usedProducts(catalogue, input.used ?? []);
  const folded = fold(input.query);
  if (!folded) {
    const products = used.slice(0, MAX_ROWS);
    return products.length ? { groups: [{ group: 'used', products }], total: used.length, shown: products.length } : NOTHING;
  }
  if (folded.length < MIN_QUERY) return NOTHING;

  const coverage = usableCoverage(catalogue, input.coverage);
  const tokens = folded.split(' ').map(tokenOf);
  const joined = folded.replace(/ /g, '');
  const digits = numberQuery(input.query);
  const isUsed = new Set(used.map((p) => p.number));
  const entries = catalogue.entries.concat(used.filter((p) => !catalogue.byNumber.has(p.number)).map(entryOf));
  const found: Record<string, { product: Product; rank: number }[]> = {};
  let total = 0;
  for (const e of entries) {
    const exactNumber = digits !== null && e.digits === digits;
    const r = exactNumber ? 0 : rank(tokens, joined, e);
    if (r === null) continue;
    const group: Group = exactNumber ? 'number' : r >= SIMILAR ? 'similar'
      : isUsed.has(e.product.number) ? 'used' : standing(e.product, coverage);
    (found[group] ??= []).push({ product: e.product, rank: r });
    total += 1;
  }

  const groups: Found['groups'] = [];
  let shown = 0;
  for (const group of ORDER) {
    const room = Math.min(MAX_ROWS - shown, group === 'similar' ? MAX_SIMILAR : MAX_ROWS);
    const rows = found[group];
    if (!rows || room <= 0) continue;
    // Stable: within one rank, the catalogue's own order (by name).
    const products = rows.sort((a, b) => a.rank - b.rank).slice(0, room).map((x) => x.product);
    groups.push({ group, products });
    shown += products.length;
  }
  return { groups, total, shown };
}
