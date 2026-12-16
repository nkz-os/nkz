import { describe, expect, it } from 'vitest';
import cases from '../fixtures/cases.json';
import { CatalogueInvalid, digitsOf, productOfNumber, readCompact, search } from '../src';
import { startsWithinOne } from '../src/search';
import { compact, coverage, load, small } from './helpers';

const catalogue = load();

interface Case { name: string; query: string; used?: string[]; authorised?: string[]; doubtful?: string[]; groups: string[]; starts: Record<string, string[]>; total?: number }

describe('the shared cases, on the register of 2026-12-11', () => {
  it.each(cases.cases as unknown as Case[])('$name', (c) => {
    const found = search({
      catalogue, query: c.query, used: c.used?.map((number) => ({ number, name: 'x' })),
      coverage: c.authorised ? coverage(catalogue.version, c.authorised, c.doubtful) : null,
    });
    expect(found.groups.map((g) => g.group)).toEqual(c.groups);
    for (const [group, numbers] of Object.entries(c.starts)) {
      const products = found.groups.find((g) => g.group === group)!.products;
      expect(products.slice(0, numbers.length).map((p) => p.number)).toEqual(numbers);
    }
    if (c.total !== undefined) expect(found.total).toBe(c.total);
  });
});

describe('numbers', () => {
  it('no two numbers of the register share their digits', () => {
    const seen = new Map<string, string>();
    for (const p of catalogue.products) {
      const digits = digitsOf(p.number);
      expect(seen.get(digits), `${p.number} and ${seen.get(digits)}`).toBeUndefined();
      seen.set(digits, p.number);
    }
    expect(seen.size).toBe(3122);
  });

  it.each(['ES-00849', 'es 00849', '00849', '849'])('%s is ES-00849', (typed) => {
    expect(productOfNumber(catalogue, typed)?.number).toBe('ES-00849');
    expect(search({ catalogue, query: typed }).groups[0]).toMatchObject({ group: 'number', products: [{ number: 'ES-00849' }] });
  });

  it('if two numbers ever share their digits both are offered and neither is taken for the other', () => {
    const c = small([['ES-00849', 'UNO'], ['849', 'DOS']]);
    expect(search({ catalogue: c, query: '0849' }).groups[0]!.products.map((p) => p.number)).toEqual(['ES-00849', '849']);
    expect(productOfNumber(c, '0849')).toBeNull();
    expect(productOfNumber(c, '849')?.name).toBe('DOS');
  });
});

describe('order and limits', () => {
  it('a crop answer of another catalogue version is not used', () => {
    const groups = (version: string) => search({ catalogue, query: 'cobre nor', coverage: coverage(version, ['22560']) }).groups.map((g) => g.group);
    expect(groups(catalogue.version)).toEqual(['crop', 'unlisted']);
    expect(groups('2026-12-04.1')).toEqual(['authorised']);
  });

  it('gives 20 rows at most and says how many there are', () => {
    const found = search({ catalogue, query: 'cobre' });
    expect(found.shown).toBe(20);
    expect(found.total).toBeGreaterThan(20);
    expect(found.groups.reduce((n, g) => n + g.products.length, 0)).toBe(20);
  });

  it('a product used before that the register no longer has is still offered, without a state', () => {
    const found = search({ catalogue, query: 'importada', used: [{ number: 'FR-123', name: 'Semilla importada' }] });
    expect(found.groups).toEqual([{ group: 'used', products: [expect.objectContaining({ number: 'FR-123', state: null })] }]);
  });

  it('one used without a number is offered only when its name is one product', () => {
    const used = [{ number: null, name: 'arges' }, { number: null, name: 'algo a mano' }];
    expect(search({ catalogue, query: '', used }).groups[0]!.products.map((p) => p.number)).toEqual(['13248']);
  });
});

describe('one letter wrong', () => {
  it.each([['argoz', 'argos'], ['agros', 'argos'], ['aros', 'argos'], ['arrgos', 'argos'], ['glifosatto', 'glifosato'], ['glifoz', 'glifosato']])(
    '%s is near %s', (typed, word) => expect(startsWithinOne(typed, word)).toBe(true));
  it.each([['argxz', 'argos'], ['ragso', 'argos'], ['cobre', 'azufre']])('%s is not near %s', (typed, word) => expect(startsWithinOne(typed, word)).toBe(false));
  it('never in a word with digits: another number is another product', () => {
    expect(search({ catalogue: small([['1', 'X 2410'], ['2', 'X 2510']]), query: 'x 2410' }).total).toBe(1);
  });
});

describe('an answer that is not a whole catalogue is a failure, never an empty one', () => {
  it.each([
    ['null', null], ['an error', { error: 'x' }], ['another format', { ...compact([['1', 'A']]), formato: 2 }],
    ['no products', { ...compact([]) }], ['a product without a number', compact([['', 'A']])],
  ])('%s', (_, answer) => expect(() => readCompact(answer)).toThrow(CatalogueInvalid));
});
