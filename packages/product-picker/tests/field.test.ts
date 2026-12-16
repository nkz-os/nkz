import { describe, expect, it } from 'vitest';
import { choose, clear, leave, noticesOf, openField, recognise, typeName, typeNumber, undoRemoval, type FieldState } from '../src';
import { small } from './helpers';

const catalogue = small([['ES-00849', 'ARGES'], ['12345', 'ARGOS'], ['11111', 'VIEJO', 'cancelado']]);
const empty = clear();
/** Typed letter by letter, as a person does, then left. */
const type = (state: FieldState, what: 'name' | 'number', text: string) => {
  let s = state;
  for (let i = 1; i <= text.length; i += 1) s = what === 'name' ? typeName(s, text.slice(0, i)) : typeNumber(s, text.slice(0, i));
  return s;
};
const typed = (state: FieldState, what: 'name' | 'number', text: string) => leave(type(state, what, text), catalogue);
const kinds = (s: FieldState) => noticesOf(s, catalogue).map((n) => n.kind);

describe('choosing', () => {
  it('fixes name and number together, and clearing empties both', () => {
    const s = choose(catalogue.products[0]!);
    expect(s).toMatchObject({ mode: 'chosen', value: { name: 'ARGES', number: 'ES-00849' } });
    expect(clear().value).toEqual({ name: '', number: '' });
  });
});

describe('typed text', () => {
  it('the number first and then the name: the number stays', () => {
    const s = typed(typed(empty, 'number', '98765'), 'name', 'Semilla importada');
    expect(s.value).toEqual({ name: 'Semilla importada', number: '98765' });
    expect(s.removed).toBeNull();
  });

  it('nothing is removed while typing: only when the input is left', () => {
    const s = typed(typed(empty, 'name', 'Producto uno'), 'number', '98765');
    const typing = type(s, 'name', 'Producto dos');
    expect(typing.value.number).toBe('98765');
    expect(noticesOf(typing, catalogue)).toEqual([]);
    const left = leave(typing, catalogue);
    expect(left.value).toEqual({ name: 'Producto dos', number: '' });
    expect(noticesOf(left, catalogue)).toEqual([{ kind: 'numberRemoved', number: '98765' }, { kind: 'numberMissing' }]);
  });

  it('a name changed and put back keeps its number, and so do accents and case', () => {
    const s = typed(typed(empty, 'name', 'Cobre'), 'number', '98765');
    expect(leave(typeName(typeName(s, 'Cob'), 'cóbre '), catalogue).value.number).toBe('98765');
  });

  it('undo gives the number back for the new name, and a later change removes it again', () => {
    const changed = typed(typed(typed(empty, 'name', 'Uno'), 'number', '98765'), 'name', 'Dos');
    const back = undoRemoval(changed, catalogue);
    expect(back.value).toEqual({ name: 'Dos', number: '98765' });
    expect(kinds(back)).toEqual(['numberUnknown']);
    expect(typed(back, 'name', 'Tres').value.number).toBe('');
  });

  it('a number put first belongs to the name written next', () => {
    const s = typed(typed(empty, 'number', '98765'), 'name', 'Uno');
    expect(typed(s, 'name', 'Dos').value.number).toBe('');
  });

  it('says that the number is missing', () => expect(kinds(typed(empty, 'name', 'Algo'))).toEqual(['numberMissing']));

  it('offers the product whose name was typed, without filling its number in', () => {
    const s = typed(empty, 'name', 'arges');
    expect(s.value).toEqual({ name: 'arges', number: '' });
    expect(noticesOf(s, catalogue)).toMatchObject([{ kind: 'nameIsProduct', product: { number: 'ES-00849' } }]);
  });

  it('says that a number is of another product', () => {
    expect(noticesOf(typed(typed(empty, 'name', 'Argos'), 'number', '849'), catalogue)).toMatchObject([{ kind: 'numberIsOther', product: { name: 'ARGES' } }]);
  });

  it('says that a number is not in the catalogue, and of which day, and keeps it', () => {
    const s = typed(typed(empty, 'name', 'Semilla'), 'number', 'FR 2090');
    expect(s.value.number).toBe('FR 2090');
    expect(noticesOf(s, catalogue)).toEqual([{ kind: 'numberUnknown', date: '2026-12-11' }]);
  });

  it('writes a number typed short as the register does, and name and number that agree are the product', () => {
    const s = typed(typed(empty, 'name', 'arges'), 'number', '849');
    expect(s).toMatchObject({ mode: 'chosen', value: { name: 'arges', number: 'ES-00849' } });
  });
});

describe('a stored record', () => {
  it('is recognised when the catalogue arrives, and never rewritten', () => {
    const stored = openField({ name: 'Arges', number: 'ES-00849' }, null);
    expect(stored.mode).toBe('free');
    expect(noticesOf(stored, null)).toEqual([]);
    expect(recognise(stored, catalogue)).toMatchObject({ mode: 'chosen', value: { name: 'Arges', number: 'ES-00849' } });
  });
  it('whose number is of another product opens as typed text, with the notice', () => {
    const stored = openField({ name: 'Argos', number: 'ES-00849' }, catalogue);
    expect(stored).toMatchObject({ mode: 'free', value: { name: 'Argos', number: 'ES-00849' } });
    expect(kinds(stored)).toEqual(['numberIsOther']);
  });
  it('is not turned into a product while it is being typed', () => {
    expect(recognise(typeNumber(openField({ name: 'ARGES', number: '' }, catalogue), 'ES-00849'), catalogue).mode).toBe('free');
  });
});
