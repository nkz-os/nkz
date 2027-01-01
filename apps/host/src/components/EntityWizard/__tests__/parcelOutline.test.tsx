/** A parcel cannot leave the geometry step without its outline, and the summary says it has one. */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { Geometry } from 'geojson';

const wizard = vi.hoisted(() => ({ entityType: 'AgriParcel' as string, formData: {} as Record<string, unknown> }));
vi.mock('../WizardContext', () => ({ useWizard: () => wizard }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));

import { validateStep } from '../stepValidation';
import { validateGeometryStep } from '../iotValidation';
import { StepSummary } from '../steps/StepSummary';

const polygon: Geometry = { type: 'Polygon', coordinates: [[[-1.6, 42.8], [-1.5, 42.8], [-1.5, 42.9], [-1.6, 42.8]]] };
const multi: Geometry = { type: 'MultiPolygon', coordinates: [polygon.coordinates as number[][][]] };
const point: Geometry = { type: 'Point', coordinates: [-1.6, 42.8] };
const form = (geometry: Geometry | null) => ({ macroCategory: 'assets', name: 'North field', geometry }) as never;
const placement = (mode: string, stamped = 0) => ({ mode, stampedInstances: Array.from({ length: stamped }, () => ({ lat: 42.8, lng: -1.6 })) }) as never;
const OUTLINE = 'wizard.validation.outline_required';

describe('a parcel needs its outline', () => {
  it('is refused without a geometry, or with one that is not an area', () => {
    expect(validateGeometryStep('AgriParcel', null)).toBe(OUTLINE);
    expect(validateGeometryStep('AgriParcel', undefined)).toBe(OUTLINE);
    expect(validateGeometryStep('AgriParcel', point)).toBe(OUTLINE);
    expect(validateGeometryStep('AgriParcel', { type: 'LineString', coordinates: [[-1.6, 42.8], [-1.5, 42.9]] })).toBe(OUTLINE);
  });

  it('is accepted with a polygon or a multipolygon', () => {
    expect(validateGeometryStep('AgriParcel', polygon)).toBeNull();
    expect(validateGeometryStep('AgriParcel', multi)).toBeNull();
  });

  it('holds the geometry step of the wizard, in every placement mode', () => {
    expect(validateStep('geometry', 'AgriParcel', form(null), placement('single'), true)).toBe(OUTLINE);
    expect(validateStep('geometry', 'AgriParcel', form(null), placement('stamp', 3), true)).toBe(OUTLINE);
    expect(validateStep('geometry', 'AgriParcel', form(null), placement('array', 3), true)).toBe(OUTLINE);
    expect(validateStep('geometry', 'AgriParcel', form(polygon), placement('single'), true)).toBeNull();
  });

  it('leaves the other types as they were', () => {
    expect(validateStep('geometry', 'Building', form(null), placement('single'), true)).toBeNull();
    expect(validateStep('geometry', 'Building', form(null), placement('stamp', 2), true)).toBeNull();
    expect(validateStep('geometry', 'Building', form(null), placement('stamp', 0), true)).toBe('wizard.validation.stamp_required');
    expect(validateGeometryStep('Device', polygon)).toBe('wizard.validation.point_required');
  });
});

describe('summary of a parcel', () => {
  it('says the outline is drawn, not the name of a geometry type', () => {
    wizard.entityType = 'AgriParcel'; wizard.formData = { macroCategory: 'assets', name: 'North field', geometry: polygon };
    render(<StepSummary />);
    expect(screen.getByText('wizard.summary.outline_drawn')).toBeTruthy();
    expect(screen.queryByText('Polygon')).toBeNull();
  });

  it('keeps the geometry type for other entities', () => {
    wizard.entityType = 'Building'; wizard.formData = { macroCategory: 'assets', name: 'Barn', geometry: polygon };
    render(<StepSummary />);
    expect(screen.getByText('Polygon')).toBeTruthy();
  });
});

describe('a parcel that is part of another', () => {
  const parent = { type: 'Polygon', coordinates: [[[-1.7, 42.7], [-1.4, 42.7], [-1.4, 43.0], [-1.7, 43.0], [-1.7, 42.7]]] };
  const far: Geometry = { type: 'Polygon', coordinates: [[[2.0, 41.0], [2.1, 41.0], [2.1, 41.1], [2.0, 41.0]]] };
  const part = (geometry: Geometry, isSubdivision = true) =>
    ({ macroCategory: 'assets', name: 'Plot', geometry, isSubdivision, parentEntity: { id: 'urn:ngsi-ld:AgriParcel:acme:p1', geometry: parent } }) as never;

  it('cannot go on with an outline outside its parent, even if the parent was chosen after drawing', () => {
    expect(validateStep('geometry', 'AgriParcel', part(far), placement('single') as never, true)).toBe('wizard.geometry.outside_parent');
  });
  it('goes on when the outline is inside, or when it is no longer a part', () => {
    expect(validateStep('geometry', 'AgriParcel', part(polygon), placement('single') as never, true)).toBeNull();
    expect(validateStep('geometry', 'AgriParcel', part(far, false), placement('single') as never, true)).toBeNull();
  });
});
