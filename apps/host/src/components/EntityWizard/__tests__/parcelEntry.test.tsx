import { describe, expect, it, vi, beforeEach } from 'vitest';
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import type { ReactNode } from 'react';
import { newDevicePath, newParcelPath, readNewDevice, readNewParcel, withoutNewParcel, wizardStartFor } from '../parcelEntry';
import { useNewParcelRequest } from '../useNewParcelRequest';
import { ParcelGoesToMap } from '../ParcelGoesToMap';
import { WizardProvider, useWizard } from '../WizardContext';
import { StepGeoAssetConfig } from '../steps/StepGeoAssetConfig';
import { submitGeoAsset } from '../submission/submitGeoAsset';
import { INITIAL_STATE } from '@/machines/placementMachine';
import type { GeoAssetFormData } from '../types';

const createParcel = vi.fn();
vi.mock('@/services/parcelApi', () => ({ parcelApi: { createParcel: (...a: unknown[]) => createParcel(...a) } }));
vi.mock('@/services/api', () => ({ default: { createSDMEntity: vi.fn(), listParcels: vi.fn().mockResolvedValue([]) } }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k }) }));
vi.mock('../useTouchParcel', () => ({ useTouchParcel: () => ({ state: 'none', usable: false, retry: vi.fn() }) }));
vi.mock('../TouchParcel', () => ({ TouchParcel: () => null }));
vi.mock('../ParentEntitySelector', () => ({ ParentEntitySelector: () => <div>parent-selector</div> }));
vi.mock('../GeometryEditor', () => ({
  GeometryEditor: ({ onGeometryChange }: { onGeometryChange: (g: unknown) => void }) => (
    <button onClick={() => onGeometryChange({ type: 'Polygon', coordinates: [[[0, 0], [0, 1], [1, 1], [0, 0]]] })}>draw</button>
  ),
}));

describe('the address that asks for a new parcel', () => {
  it('is the 3D map with the request, and says where the person came from', () => {
    expect(newParcelPath()).toBe('/entities?new=parcel');
    expect(newParcelPath('dashboard')).toBe('/entities?new=parcel&from=dashboard');
  });
  it('is read back, and anything else is not a request', () => {
    expect(readNewParcel('?new=parcel&from=dashboard')).toEqual({ requested: true, from: 'dashboard' });
    expect(readNewParcel('?new=parcel&from=elsewhere')).toEqual({ requested: true, from: null });
    expect(readNewParcel('?new=sensor')).toEqual({ requested: false, from: null });
    expect(readNewParcel('')).toEqual({ requested: false, from: null });
  });
  it('is removed without touching the rest of the address', () => {
    expect(withoutNewParcel('?new=parcel&from=dashboard')).toBe('');
    expect(withoutNewParcel('?focus=p1&new=parcel')).toBe('?focus=p1');
  });
});

describe('arriving with the request', () => {
  const at = (path: string, mayCreate: boolean) => {
    const wrapper = ({ children }: { children: ReactNode }) => <MemoryRouter initialEntries={[path]}>{children}</MemoryRouter>;
    return renderHook(() => {
      const location = useLocation();
      return { ...useNewParcelRequest(mayCreate), search: location.search, pathname: location.pathname };
    }, { wrapper });
  };
  it('opens once and leaves the address clean, so a reload does not repeat it', () => {
    const { result } = at('/entities?new=parcel&from=dashboard', true);
    expect(result.current.request).toEqual({ kind: 'parcel', from: 'dashboard' });
    expect(result.current.search).toBe('');
    act(() => result.current.closed());
    expect(result.current.request).toBeNull();
  });
  it('sends a person who gives up back to the Panel they came from', () => {
    const { result } = at('/entities?new=parcel&from=dashboard', true);
    act(() => result.current.closed());
    expect(result.current.pathname).toBe('/dashboard');
  });
  it('keeps a person who created the parcel on the map: the wizard reports success, then closes', () => {
    const { result } = at('/entities?new=parcel&from=dashboard', true);
    act(() => { result.current.created(); result.current.closed(); });
    expect(result.current.pathname).toBe('/entities');
    expect(result.current.request).toBeNull();
  });
  it('stays on the map when the person was already there', () => {
    const { result } = at('/entities?new=parcel', true);
    act(() => result.current.closed());
    expect(result.current.pathname).toBe('/entities');
  });
  it('does nothing for a person who may not create elements, and still cleans the address', () => {
    const { result } = at('/entities?new=parcel', false);
    expect(result.current.request).toBeNull();
    expect(result.current.search).toBe('');
  });
  it('does nothing without the request', () => {
    expect(at('/entities', true).result.current.request).toBeNull();
  });
});

describe('a new sensor asked for from the Sensors page', () => {
  const at = (path: string, mayCreateParcel: boolean, mayCreateDevice: boolean) => {
    const wrapper = ({ children }: { children: ReactNode }) => <MemoryRouter initialEntries={[path]}>{children}</MemoryRouter>;
    return renderHook(() => {
      const location = useLocation();
      return { ...useNewParcelRequest(mayCreateParcel, mayCreateDevice), search: location.search, pathname: location.pathname };
    }, { wrapper });
  };
  it('has its own address on the 3D map, read back as a sensor and never as a parcel', () => {
    expect(newDevicePath('sensors')).toBe('/entities?new=device&from=sensors');
    expect(readNewDevice('?new=device&from=sensors')).toEqual({ requested: true, from: 'sensors' });
    expect(readNewDevice('?new=parcel')).toEqual({ requested: false, from: null });
    expect(readNewParcel('?new=device&from=sensors').requested).toBe(false);
    expect(withoutNewParcel('?new=device&from=sensors&focus=p1')).toBe('?focus=p1');
  });
  it('opens the sensor wizard once and leaves the address clean', () => {
    const { result } = at('/entities?new=device&from=sensors', false, true);
    expect(result.current.request).toEqual({ kind: 'device', from: 'sensors' });
    expect(result.current.search).toBe('');
  });
  it('keeps every step of the sensor wizard, type included; a parcel still starts on its outline', () => {
    expect(wizardStartFor({ kind: 'device' })).toEqual({ initialEntityType: 'Device', skipTypeStep: false });
    expect(wizardStartFor({ kind: 'parcel' })).toEqual({ initialEntityType: 'AgriParcel', skipTypeStep: true });
    expect(wizardStartFor(null)).toEqual({ skipTypeStep: false });
  });
  it('sends a person who gives up back to the Sensors page', () => {
    const { result } = at('/entities?new=device&from=sensors', false, true);
    act(() => result.current.closed());
    expect(result.current.pathname).toBe('/sensors');
  });
  it('keeps a person who registered the sensor on the map', () => {
    const { result } = at('/entities?new=device&from=sensors', false, true);
    act(() => { result.current.created(); result.current.closed(); });
    expect(result.current.pathname).toBe('/entities');
  });
  it('does nothing for a role that may create parcels but not register sensors, and cleans the address', () => {
    const { result } = at('/entities?new=device&from=sensors', true, false);
    expect(result.current.request).toBeNull();
    expect(result.current.search).toBe('');
  });
  it('does not let the sensor permission open a parcel request', () => {
    expect(at('/entities?new=parcel', false, true).result.current.request).toBeNull();
  });
});

describe('a preset type', () => {
  const start = (skipTypeStep: boolean) => renderHook(() => useWizard(), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <WizardProvider initialEntityType="AgriParcel" skipTypeStep={skipTypeStep}>{children}</WizardProvider>
    ),
  });
  it('starts on the outline when asked to skip the type', () => {
    expect(start(true).result.current.currentStep.id).toBe('geometry');
  });
  it('starts on the type step otherwise, as before', () => {
    expect(start(false).result.current.currentStep.id).toBe('type');
  });
});

describe('the data of a parcel', () => {
  const Data = ({ type }: { type: string }) => {
    const w = useWizard();
    return <><button onClick={() => w.setEntityType(type)}>pick</button>{w.formData && <StepGeoAssetConfig />}<output>{JSON.stringify(w.formData)}</output></>;
  };
  const open = (type: string) => {
    const view = render(<WizardProvider><Data type={type} /></WizardProvider>);
    fireEvent.click(screen.getByText('pick'));
    return view;
  };
  it('shows name and crop, and folds the rest under "more details"', () => {
    const { container } = open('AgriParcel');
    const folded = container.querySelector('details') as HTMLDetailsElement;
    expect(folded.open).toBe(false);
    expect(folded.querySelector('summary')?.textContent).toBe('wizard.asset.more_details');
    for (const key of ['description_placeholder', 'municipality_placeholder', 'province_placeholder', 'cadastral_reference_placeholder']) {
      const field = container.querySelector(`[placeholder$="${key}"]`);
      expect(folded.contains(field)).toBe(true);
    }
    expect(folded.contains(screen.getByPlaceholderText('wizard.asset.crop_type_placeholder'))).toBe(false);
    expect(folded.contains(screen.getByPlaceholderText('wizard.asset.name_placeholder'))).toBe(false);
  });
  it('keeps what is typed in the folded fields', () => {
    const { container } = open('AgriParcel');
    fireEvent.change(screen.getByPlaceholderText('wizard.asset.municipality_placeholder'), { target: { value: 'Town' } });
    fireEvent.change(screen.getByPlaceholderText('wizard.asset.cadastral_reference_placeholder'), { target: { value: 'REF-1' } });
    expect(container.querySelector('output')?.textContent).toContain('"municipality":"Town"');
    expect(container.querySelector('output')?.textContent).toContain('"cadastralReference":"REF-1"');
  });
  it('does not ask here whether it is part of another parcel: that goes with the outline', () => {
    open('AgriParcel');
    expect(screen.queryByText('wizard.asset.create_as_subdivision')).toBeNull();
  });
  it('another asset that can be a subdivision still asks it with its data', () => {
    open('AgriBuilding');
    expect(screen.getByText('wizard.asset.create_as_subdivision')).toBeTruthy();
  });
});

describe('what a parcel sends', () => {
  beforeEach(() => createParcel.mockReset());
  const outline = { type: 'Polygon', coordinates: [[[0, 0], [0, 1], [1, 1], [0, 0]]] };
  const form = (extra: Partial<GeoAssetFormData>): GeoAssetFormData => ({
    macroCategory: 'assets', name: 'North field', description: '', geometryType: 'Polygon', geometry: outline,
    isSubdivision: false, parentEntity: null, additionalAttributes: {}, ...extra,
  } as unknown as GeoAssetFormData);

  it('is the same call with the same fields as before the steps changed order', async () => {
    await submitGeoAsset('AgriParcel', form({
      description: 'Near the river', municipality: 'Town', province: 'Region', cadastralReference: 'REF-1', cropType: 'wheat',
    }), INITIAL_STATE);
    expect(createParcel).toHaveBeenCalledTimes(1);
    expect(createParcel).toHaveBeenCalledWith({
      name: 'North field', geometry: outline, municipality: 'Town', province: 'Region', cadastralReference: 'REF-1',
      cropType: 'wheat', notes: 'Near the river', ndviEnabled: true, refParent: undefined,
    });
  });
  it('sends empty optional fields as before when "more details" was never opened', async () => {
    await submitGeoAsset('AgriParcel', form({}), INITIAL_STATE);
    expect(createParcel).toHaveBeenCalledWith({
      name: 'North field', geometry: outline, municipality: '', province: '', cadastralReference: undefined,
      cropType: '', notes: '', ndviEnabled: true, refParent: undefined,
    });
  });
  it('sends the parent of a subdivision', async () => {
    await submitGeoAsset('AgriParcel', form({
      isSubdivision: true, parentEntity: { id: 'urn:ngsi-ld:AgriParcel:acme:p1', type: 'AgriParcel', name: 'P1', geometry: null },
    } as Partial<GeoAssetFormData>), INITIAL_STATE);
    expect(createParcel.mock.calls[0][0].refParent).toBe('urn:ngsi-ld:AgriParcel:acme:p1');
  });
});

describe('the outline step', () => {
  it('drops the "draw the outline" message once an outline is drawn', async () => {
    const { StepGeometry } = await import('../steps/StepGeometry');
    const Outline = () => {
      const w = useWizard();
      return <>
        <button onClick={() => w.setError('wizard.validation.outline_required')}>refuse</button>
        <StepGeometry placementState={INITIAL_STATE} dispatchPlacement={() => undefined} />
        <output>{w.error ?? 'no-error'}</output>
      </>;
    };
    const { container } = render(
      <WizardProvider initialEntityType="AgriParcel" skipTypeStep><Outline /></WizardProvider>,
    );
    fireEvent.click(screen.getByText('refuse'));
    expect(container.querySelector('output')?.textContent).toBe('wizard.validation.outline_required');
    fireEvent.click(screen.getByText('draw'));
    expect(container.querySelector('output')?.textContent).toBe('no-error');
  });
});

describe('picking "parcel" in a wizard opened away from the map', () => {
  const open = (path: string, type: string, onLeave = vi.fn()) => {
    const Pick = () => { const w = useWizard(); return <button onClick={() => w.setEntityType(type)}>pick</button>; };
    const Where = () => { const l = useLocation(); return <output>{l.pathname + l.search}</output>; };
    const view = render(
      <MemoryRouter initialEntries={[path]}>
        <WizardProvider><ParcelGoesToMap onLeave={onLeave} /><Pick /></WizardProvider>
        <Where />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByText('pick'));
    const where = view.container.querySelector('output')?.textContent;
    view.unmount();
    return { where, onLeave };
  };
  it('closes it and opens the map, remembering the Panel', () => {
    const { where, onLeave } = open('/dashboard', 'AgriParcel');
    expect(where).toBe('/entities?new=parcel&from=dashboard');
    expect(onLeave).toHaveBeenCalledTimes(1);
  });
  it('does the same from any other screen, with nowhere to go back to', () => {
    expect(open('/sensors', 'AgriParcel').where).toBe('/entities?new=parcel');
  });
  it('leaves the map page and the other types alone', () => {
    const onMap = open('/entities', 'AgriParcel');
    expect(onMap.where).toBe('/entities');
    expect(onMap.onLeave).not.toHaveBeenCalled();
    const building = open('/dashboard', 'AgriBuilding');
    expect(building.where).toBe('/dashboard');
    expect(building.onLeave).not.toHaveBeenCalled();
  });
});
