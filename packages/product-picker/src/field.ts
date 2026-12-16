/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

import { fold, productOfName, productOfNumber, type Catalogue, type Product } from './catalogue';

/** The name and the number a form keeps and sends. */
export interface ProductValue { name: string; number: string }

/**
 * The product field. `chosen`: a product of the catalogue, its name and number fixed together. `free`: typed text,
 * with the number apart. A step never leaves the number of one product beside the name of another in silence.
 */
export interface FieldState {
  mode: 'chosen' | 'free';
  value: ProductValue;
  /** The name there was when the number was put: a different one later means the number is of something else. */
  nameOfNumber: string;
  /** The number just removed because the name changed, to offer it back. */
  removed: string | null;
  /** The input being typed in: nothing is judged or removed until it is left. */
  typing: 'name' | 'number' | null;
}

const same = (a: string, b: string) => fold(a) === fold(b);

/** A stored or empty value. Never rewritten here: only recognised as a product when name and number agree. */
export function openField(value: ProductValue, catalogue: Catalogue | null): FieldState {
  const state: FieldState = { mode: 'free', value, nameOfNumber: value.number ? value.name : '', removed: null, typing: null };
  return recognise(state, catalogue);
}

/** Once the catalogue is there (or an input is left): name and number of one product become that product. */
export function recognise(state: FieldState, catalogue: Catalogue | null): FieldState {
  if (state.mode === 'chosen' || state.typing || !catalogue) return state;
  const { name, number } = state.value;
  const product = number ? productOfNumber(catalogue, number) : null;
  return product && same(product.name, name) ? { ...state, mode: 'chosen' } : state;
}

export function choose(product: Product): FieldState {
  const value = { name: product.name, number: product.number };
  return { mode: 'chosen', value, nameOfNumber: product.name, removed: null, typing: null };
}

export function clear(): FieldState {
  return { mode: 'free', value: { name: '', number: '' }, nameOfNumber: '', removed: null, typing: null };
}

export function typeName(state: FieldState, name: string): FieldState {
  return { ...state, mode: 'free', value: { ...state.value, name }, typing: 'name' };
}

export function typeNumber(state: FieldState, number: string): FieldState {
  return { ...state, mode: 'free', value: { ...state.value, number }, nameOfNumber: state.value.name, removed: null, typing: 'number' };
}

/**
 * An input is left. A number put for another name is removed (and offered back); a number typed short is written
 * as the register writes it.
 */
export function leave(state: FieldState, catalogue: Catalogue | null): FieldState {
  if (!state.typing) return state;
  const name = state.value.name.trim();
  let number = state.value.number.trim();
  let { removed } = state;
  if (number && state.nameOfNumber.trim() && !same(name, state.nameOfNumber)) {
    removed = number;
    number = '';
  }
  const product = number && catalogue ? productOfNumber(catalogue, number) : null;
  if (product) number = product.number;
  return recognise({ ...state, value: { name, number }, nameOfNumber: number ? name : '', removed, typing: null }, catalogue);
}

/** The number removed goes back, now for the name there is. */
export function undoRemoval(state: FieldState, catalogue: Catalogue | null): FieldState {
  if (!state.removed) return state;
  return recognise({
    ...state, value: { ...state.value, number: state.removed }, nameOfNumber: state.value.name, removed: null, typing: null,
  }, catalogue);
}

export type Notice =
  | { kind: 'numberRemoved'; number: string }
  | { kind: 'numberMissing' }
  /** The name typed is exactly this product's: offered, never filled in alone. */
  | { kind: 'nameIsProduct'; product: Product }
  /** The number is this product's, and the name says another thing. */
  | { kind: 'numberIsOther'; product: Product }
  | { kind: 'numberUnknown'; date: string };

/** What the user must see about typed text. Facts of the register: none of them blocks. */
export function noticesOf(state: FieldState, catalogue: Catalogue | null): Notice[] {
  if (state.mode === 'chosen' || state.typing) return [];
  const { name, number } = state.value;
  const out: Notice[] = [];
  if (!number) {
    if (state.removed) out.push({ kind: 'numberRemoved', number: state.removed });
    const product = name && catalogue ? productOfName(catalogue, name) : null;
    if (product) out.push({ kind: 'nameIsProduct', product });
    else if (name) out.push({ kind: 'numberMissing' });
    return out;
  }
  if (!catalogue) return out;
  const product = productOfNumber(catalogue, number);
  if (product) {
    if (!same(product.name, name)) out.push({ kind: 'numberIsOther', product });
  } else if (!digitsShared(catalogue, number)) out.push({ kind: 'numberUnknown', date: catalogue.date });
  return out;
}

const digitsShared = (catalogue: Catalogue, number: string) =>
  (catalogue.byDigits.get(number.replace(/\D/g, '').replace(/^0+/, '')) ?? []).length > 1;
