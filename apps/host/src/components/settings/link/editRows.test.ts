import { describe, expect, it } from 'vitest';
import type { LinkOutput } from '@/services/dataloggersApi';
import { buildOutputs, outputsAreSendable, type Parameter } from './outputRows';
import { canTickInEdit, rowsFromAssigned, undeclaredStillTicked, windowForEdit } from './editRows';

const PARAMS: Parameter[] = [
  { sdmAttribute: 'windSpeed', unitCode: 'MTS' },
  { sdmAttribute: 'windDirection', unitCode: 'DD' },
  { sdmAttribute: 'airTemperature', unitCode: 'CEL' },
];
function output(over: Partial<LinkOutput> & Pick<LinkOutput, 'outputUid' | 'name'>): LinkOutput {
  return {
    unit: null, valueType: 'Number', declared: true, duplicateName: false,
    proposal: null, problem: null, assigned: null, assignedProblem: null, ...over,
  };
}
const published = output({
  outputUid: 'a', name: 'ws', assigned: { sdmAttribute: 'windSpeed', statistics: ['max', 'mean'] },
  proposal: { sdmAttribute: 'windSpeed', unitCode: 'MTS', statistics: ['mean'] },
});
const free = output({ outputUid: 'b', name: 'temp', proposal: { sdmAttribute: 'airTemperature', unitCode: 'CEL', statistics: ['mean'] } });

describe('rowsFromAssigned (R50)', () => {
  it('ticks an assigned output with its parameter and statistics in canonical order', () => {
    expect(rowsFromAssigned([published], PARAMS).a).toEqual({ ticked: true, sdmAttribute: 'windSpeed', statistics: ['mean', 'max'] });
  });
  it('leaves an unassigned output unticked with its proposal prefilled', () => {
    expect(rowsFromAssigned([published, free], PARAMS).b).toEqual({ ticked: false, sdmAttribute: 'airTemperature', statistics: ['mean'] });
  });
  it('never prefills a proposal with a parameter an assigned row already uses', () => {
    const clash = output({ outputUid: 'c', name: 'ws2', proposal: { sdmAttribute: 'windSpeed', unitCode: 'MTS', statistics: ['mean'] } });
    expect(rowsFromAssigned([clash, published], PARAMS).c.sdmAttribute).toBe('');
  });
  it('keeps an assigned row ticked even with a problem or an assigned problem', () => {
    const bad = output({ ...published, outputUid: 'd', problem: 'unit_mismatch', assignedProblem: 'unit_mismatch' });
    expect(rowsFromAssigned([bad], PARAMS).d.ticked).toBe(true);
  });
});

describe('canTickInEdit', () => {
  it('a new row follows the place rules', () => {
    expect(canTickInEdit(free)).toBe(true);
    expect(canTickInEdit(output({ ...free, problem: 'unit_unknown' }))).toBe(false);
    expect(canTickInEdit(output({ ...free, duplicateName: true }))).toBe(false);
    expect(canTickInEdit(output({ ...free, declared: false }))).toBe(false);
  });
  it('an assigned row stays editable with a problem, but not once undeclared', () => {
    expect(canTickInEdit(output({ ...published, problem: 'unit_mismatch', assignedProblem: 'unit_mismatch' }))).toBe(true);
    expect(canTickInEdit(output({ ...published, declared: false }))).toBe(false);
  });
});

describe('edit mode body and Save rule', () => {
  const rows = (o: LinkOutput[]) => rowsFromAssigned(o, PARAMS);
  it('an assigned row with a problem is sent and sendable when complete', () => {
    const o = output({ ...published, problem: 'unit_mismatch' });
    expect(buildOutputs([o], rows([o]), canTickInEdit)).toEqual([{ outputUid: 'a', sdmAttribute: 'windSpeed', statistics: ['mean', 'max'] }]);
    expect(outputsAreSendable([o], rows([o]), PARAMS, canTickInEdit)).toBe(true);
  });
  it('place rules still refuse that same output', () => {
    const o = output({ ...published, problem: 'unit_mismatch' });
    expect(buildOutputs([o], rows([o]))).toEqual([]);
  });
  it('nothing ticked is not sendable', () => {
    const o = output({ ...published });
    expect(outputsAreSendable([o], { a: { ...rows([o]).a, ticked: false } }, PARAMS, canTickInEdit)).toBe(false);
  });
  it('an undeclared output that is still ticked is reported', () => {
    const o = output({ ...published, declared: false });
    expect(undeclaredStillTicked([o], rows([o]))).toBe(true);
    expect(undeclaredStillTicked([o], { a: { ...rows([o]).a, ticked: false } })).toBe(false);
  });
});

describe('windowForEdit (R50)', () => {
  it.each([60, 120, 300, 600, 900, 1800, 3600])('%i is one of the selector values', (s) => {
    expect(windowForEdit(s)).toEqual({ seconds: s, known: true });
  });
  it.each([null, 0, 45, 1200, 86400])('%s shows the default 60 and says no window was held', (s) => {
    expect(windowForEdit(s)).toEqual({ seconds: 60, known: false });
  });
});
