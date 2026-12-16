/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

/** The compact catalogue of the official register, as the backend sends it and as it is searched. */

export const FORMAT = 1;

export interface Product {
  number: string;
  name: string;
  substance: string | null;
  /** As the register names it: autorizado, cancelado, suspendido. Null: used before, not in this catalogue. */
  state: string | null;
  registeredOn: string | null;
  saleLimit: string | null;
}

export interface Catalogue {
  version: string;
  /** Day of the register's data (YYYY-MM-DD). */
  date: string;
  source: string;
  products: Product[];
  /** One entry per product, same order: what the search reads. */
  entries: Entry[];
  byNumber: Map<string, Product>;
  byDigits: Map<string, Product[]>;
  byName: Map<string, Product[]>;
}

export interface Entry {
  product: Product;
  words: string[];
  /** The name without spaces or signs: «F 60» and «F-60» are found by «f60». */
  joined: string;
  substanceWords: string[];
  substanceJoined: string;
  digits: string;
}

export class CatalogueInvalid extends Error {
  constructor(reason: string) {
    super(`product catalogue: ${reason}`);
    this.name = 'CatalogueInvalid';
  }
}

/** Without accents, signs or case, words parted by one space. */
export function fold(text: string | null | undefined): string {
  return (text ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ').trim();
}

/** The digits of a registry number, without leading zeros: ES-00849 → 849. Empty when it has none. */
export function digitsOf(number: string): string {
  return number.replace(/\D/g, '').replace(/^0+/, '');
}

/** The digits of a text that is only a registry number («849», «00849», «ES-00849»), else null. */
export function numberQuery(text: string): string | null {
  const found = /^\s*(?:es)?[\s-]*(\d+)\s*$/i.exec(text);
  return found ? digitsOf(found[1]!) || null : null;
}

const words = (folded: string) => (folded ? folded.split(' ') : []);

function push<T>(map: Map<string, T[]>, key: string, value: T): void {
  if (!key) return;
  const list = map.get(key);
  if (list) list.push(value);
  else map.set(key, [value]);
}

export function entryOf(product: Product): Entry {
  const name = fold(product.name);
  const substance = fold(product.substance);
  return {
    product, words: words(name), joined: name.replace(/ /g, ''), substanceWords: words(substance),
    substanceJoined: substance.replace(/ /g, ''), digits: digitsOf(product.number),
  };
}

const text = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v.trim() : null);

export type CompactAnswer = { unchanged: true; version: string } | { unchanged: false; catalogue: Catalogue };

/**
 * A backend answer (or a stored copy). Throws CatalogueInvalid on anything that is not a whole catalogue of
 * this format: a bad answer is a failed load, never a catalogue without products.
 */
export function readCompact(body: unknown): CompactAnswer {
  if (!body || typeof body !== 'object') throw new CatalogueInvalid('not an object');
  const b = body as Record<string, unknown>;
  const version = text(b.version);
  if (b.formato !== FORMAT || !version) throw new CatalogueInvalid(`format ${String(b.formato)}`);
  if (b.sin_cambios === true) return { unchanged: true, version };
  const date = text(b.fecha_mapa);
  if (!date || !Array.isArray(b.productos) || b.productos.length === 0) throw new CatalogueInvalid('no products');
  const products = b.productos.map((row: unknown): Product => {
    const cells = Array.isArray(row) ? row : [];
    const number = text(cells[0]);
    const name = text(cells[1]);
    if (!number || !name) throw new CatalogueInvalid('a product without number or name');
    return { number, name, substance: text(cells[2]), state: text(cells[3]), registeredOn: text(cells[4]), saleLimit: text(cells[5]) };
  });
  const byNumber = new Map<string, Product>();
  const byDigits = new Map<string, Product[]>();
  const byName = new Map<string, Product[]>();
  for (const p of products) {
    byNumber.set(p.number, p);
    push(byDigits, digitsOf(p.number), p);
    push(byName, fold(p.name), p);
  }
  return {
    unchanged: false,
    catalogue: { version, date, source: text(b.fuente) ?? '', products, entries: products.map(entryOf), byNumber, byDigits, byName },
  };
}

/** The product of a registry number however it is written; null when none, or when its digits name several. */
export function productOfNumber(catalogue: Catalogue, number: string): Product | null {
  const typed = number.replace(/\s+/g, '').toUpperCase();
  const exact = catalogue.byNumber.get(typed);
  if (exact) return exact;
  const digits = numberQuery(number);
  const found = digits ? catalogue.byDigits.get(digits) ?? [] : [];
  return found.length === 1 ? found[0]! : null;
}

/** The product with exactly this name, if only one has it. */
export function productOfName(catalogue: Catalogue, name: string): Product | null {
  const found = catalogue.byName.get(fold(name)) ?? [];
  return found.length === 1 ? found[0]! : null;
}

/** The products authorised for one crop, by the server's rules. */
export interface Coverage {
  version: string | null;
  cropKnown: boolean;
  authorised: Set<string>;
  doubtful: Set<string>;
}

export function readCoverage(body: unknown): Coverage {
  const b = (body ?? {}) as Record<string, unknown>;
  if (typeof b !== 'object' || typeof b.cultivo_reconocido !== 'boolean' || !Array.isArray(b.autorizados) || !Array.isArray(b.dudosos)) {
    throw new CatalogueInvalid('crop coverage');
  }
  return { version: text(b.version), cropKnown: b.cultivo_reconocido, authorised: new Set(b.autorizados.map(String)), doubtful: new Set(b.dudosos.map(String)) };
}

/** A product the holding has used, latest first. */
export interface UsedProduct { name: string; number: string | null }
