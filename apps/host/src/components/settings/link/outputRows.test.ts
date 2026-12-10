import { describe, expect, it } from 'vitest';
import type { LinkOutput } from '@/services/dataloggersApi';
import { outputsAreSendable, type OutputRows } from './outputRows';

const PARAMS = [{ sdmAttribute: 'windSpeed', unitCode: 'MTS' }, { sdmAttribute: 'airTemperature', unitCode: 'CEL' }];
const out = (outputUid: string): LinkOutput => ({
  outputUid, name: outputUid, unit: null, valueType: 'Number', declared: true, duplicateName: false,
  proposal: null, problem: null, assigned: null, assignedProblem: null,
});

describe('outputsAreSendable', () => {
  it('refuses two ticked rows that use the same parameter (the server answers duplicate_parameter)', () => {
    const rows: OutputRows = {
      a: { ticked: true, sdmAttribute: 'windSpeed', statistics: ['mean'] },
      b: { ticked: true, sdmAttribute: 'windSpeed', statistics: ['mean'] },
    };
    expect(outputsAreSendable([out('a'), out('b')], rows, PARAMS)).toBe(false);
  });
  it('control: two different parameters are sendable', () => {
    const rows: OutputRows = {
      a: { ticked: true, sdmAttribute: 'windSpeed', statistics: ['mean'] },
      b: { ticked: true, sdmAttribute: 'airTemperature', statistics: ['mean'] },
    };
    expect(outputsAreSendable([out('a'), out('b')], rows, PARAMS)).toBe(true);
  });
  it('an unticked row with the same parameter does not count', () => {
    const rows: OutputRows = {
      a: { ticked: true, sdmAttribute: 'windSpeed', statistics: ['mean'] },
      b: { ticked: false, sdmAttribute: 'windSpeed', statistics: ['mean'] },
    };
    expect(outputsAreSendable([out('a'), out('b')], rows, PARAMS)).toBe(true);
  });
});
