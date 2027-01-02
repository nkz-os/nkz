/** First parcel: the shortcut enters the wizard, the name error sits by its field, and the geometry step shows only what a parcel uses. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import type { ComponentProps, ReactNode } from 'react';

vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));
vi.mock('@/services/api', () => ({ default: { getSDMEntityInstances: vi.fn(async () => []) } }));
vi.mock('../GeometryEditor', () => ({ GeometryEditor: (p: { geometryType: string }) => <div data-testid="editor">{p.geometryType}</div> }));
vi.mock('../useTouchParcel', () => ({ useTouchParcel: () => ({ state: 'none', usable: false, retry: vi.fn() }) }));
vi.mock('../TouchParcel', () => ({ TouchParcel: () => null }));
vi.mock('../StampTool', () => ({ StampTool: () => null }));
vi.mock('../ArrayTool', () => ({ ArrayTool: () => null }));
vi.mock('../LineTool', () => ({ LineTool: () => null }));
vi.mock('../AssetBrowser', () => ({ AssetBrowser: () => null }));
vi.mock('../PlacementModeSelector', () => ({ PlacementModeSelector: () => <div data-testid="modes" /> }));

import { WizardProvider, useWizard } from '../WizardContext';
import { StepTypeSelection } from '../steps/StepTypeSelection';
import { StepGeoAssetConfig } from '../steps/StepGeoAssetConfig';
import { StepGeometry } from '../steps/StepGeometry';

const wrapper = ({ children }: { children: ReactNode }) => <WizardProvider>{children}</WizardProvider>;
const Probe = () => { const w = useWizard(); return <output data-testid="step">{`${w.currentStep.id}|${w.entityType}`}</output>; };
type GeometryProps = ComponentProps<typeof StepGeometry>;

describe('shortcut to a new parcel', () => {
  it('picks the parcel and leaves the type step', () => {
    render(<WizardProvider><StepTypeSelection /><Probe /></WizardProvider>);
    expect(screen.getByTestId('step').textContent).toBe('type|null');
    fireEvent.click(screen.getByText('wizard.type_selection.new_parcel'));
    expect(screen.getByTestId('step').textContent).toBe('geometry|AgriParcel');
  });

  it('also leaves the type step when the same kind of entity was already picked', () => {
    const { result } = renderHook(() => useWizard(), { wrapper });
    act(() => result.current.setEntityType('AgriBuilding'));
    expect(result.current.currentStep.id).toBe('type');
    act(() => result.current.setEntityType('AgriParcel', { advance: true }));
    expect(result.current.currentStep.id).toBe('geometry');
    expect(result.current.entityType).toBe('AgriParcel');
  });

  it('picking a type from the list still stays on the type step', () => {
    const { result } = renderHook(() => useWizard(), { wrapper });
    act(() => result.current.setEntityType('AgriParcel'));
    expect(result.current.currentStep.id).toBe('type');
  });
});

describe('name of the asset', () => {
  const Harness = ({ error }: { error: string | null }) => {
    const w = useWizard();
    return <><button onClick={() => { w.setEntityType('AgriParcel'); }}>pick</button><button onClick={() => w.setError(error)}>fail</button>{w.formData && <StepGeoAssetConfig />}</>;
  };
  const open = (error: string | null) => {
    render(<WizardProvider><Harness error={error} /></WizardProvider>);
    fireEvent.click(screen.getByText('pick')); fireEvent.click(screen.getByText('fail'));
  };

  it('shows the missing-name error next to the field, until a name is typed', () => {
    open('wizard.validation.name_required');
    expect(screen.getByRole('alert').textContent).toBe('wizard.validation.name_required');
    const field = screen.getByPlaceholderText('wizard.asset.name_placeholder');
    expect(field.getAttribute('aria-invalid')).toBe('true');
    fireEvent.change(field, { target: { value: 'North field' } });
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('shows nothing there for another error', () => {
    open('wizard.validation.sdm_required');
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('geometry step', () => {
  const dispatch = vi.fn();
  const Step = ({ type, mode }: { type: string; mode: string }) => {
    const w = useWizard();
    return <><button onClick={() => w.setEntityType(type)}>pick</button>
      {w.formData && <StepGeometry placementState={{ mode, stampedInstances: [] } as unknown as GeometryProps['placementState']} dispatchPlacement={dispatch} />}</>;
  };
  const open = (type: string, mode = 'single') => { render(<WizardProvider><Step type={type} mode={mode} /></WizardProvider>); fireEvent.click(screen.getByText('pick')); };
  beforeEach(() => dispatch.mockReset());

  it('of a parcel shows the drawing tool alone, as an area', () => {
    open('AgriParcel');
    expect(screen.getByTestId('editor').textContent).toBe('Polygon');
    expect(screen.queryByTestId('modes')).toBeNull();
    expect(screen.queryByText('wizard.geometry.geometry_type')).toBeNull();
    expect(screen.queryByText('LineString')).toBeNull();
  });

  it('of a parcel goes back to single placement if another mode was left selected', () => {
    open('AgriParcel', 'stamp');
    expect(dispatch).toHaveBeenCalledWith({ type: 'SET_MODE', payload: 'single' });
  });

  it('of a building keeps the placement modes and the geometry types', () => {
    open('AgriBuilding');
    expect(screen.getByTestId('modes')).toBeTruthy();
    expect(screen.getByText('wizard.geometry.geometry_type')).toBeTruthy();
    expect(screen.getByText('LineString')).toBeTruthy();
    expect(dispatch).not.toHaveBeenCalled();
  });
});
