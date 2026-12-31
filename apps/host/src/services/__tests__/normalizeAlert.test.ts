// An alert's date is read from `dateIssued` (the standard attribute) and, on older alerts, from `observedAt`.
import { describe, expect, it } from 'vitest';
import { normalizeAlert } from '../api';

const base = { id: 'urn:ngsi-ld:Alert:tenant-a:frost-1', type: 'Alert' };
const NEW = '2026-12-30T05:00:00Z';
const OLD = '2026-12-01T05:00:00Z';

describe('normalizeAlert date', () => {
  it('reads dateIssued as a Property with a plain string', () => {
    expect(normalizeAlert({ ...base, dateIssued: { type: 'Property', value: NEW } }).observedAt).toBe(NEW);
  });

  it('reads dateIssued given as a DateTime object', () => {
    const alert = { ...base, dateIssued: { type: 'Property', value: { '@type': 'DateTime', '@value': NEW } } };
    expect(normalizeAlert(alert).observedAt).toBe(NEW);
  });

  it('reads dateIssued in the simplified form', () => {
    expect(normalizeAlert({ ...base, dateIssued: NEW }).observedAt).toBe(NEW);
  });

  it('still reads the older observedAt, as attribute or plain', () => {
    expect(normalizeAlert({ ...base, observedAt: { type: 'Property', value: OLD } }).observedAt).toBe(OLD);
    expect(normalizeAlert({ ...base, observedAt: OLD }).observedAt).toBe(OLD);
  });

  it('prefers dateIssued when both are present', () => {
    const alert = { ...base, dateIssued: { type: 'Property', value: NEW }, observedAt: { type: 'Property', value: OLD } };
    expect(normalizeAlert(alert).observedAt).toBe(NEW);
  });

  it('has no date when neither is there or the value is not a date string', () => {
    expect(normalizeAlert(base).observedAt).toBeUndefined();
    expect(normalizeAlert({ ...base, dateIssued: { type: 'Property', value: 42 } }).observedAt).toBeUndefined();
    expect(normalizeAlert({ ...base, dateIssued: { type: 'Property', value: '' } }).observedAt).toBeUndefined();
  });

  it('keeps the rest of the alert as before', () => {
    const alert = normalizeAlert({
      ...base, severity: { type: 'Property', value: 'high' }, refEntity: { type: 'Relationship', object: 'urn:ngsi-ld:AgriParcel:tenant-a:p1' },
    });
    expect(alert).toMatchObject({ id: base.id, type: 'Alert', severity: 'high', refEntity: 'urn:ngsi-ld:AgriParcel:tenant-a:p1' });
  });
});
