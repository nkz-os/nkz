/** The outline step of a parcel: touching it on the map first, drawing always at hand. */
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { useState, type ComponentProps } from 'react';
import type { ParcelOutlineSlotProps } from '@nekazari/sdk';

const MODULE = 'catastro-spain';
const world = vi.hoisted(() => ({
  roles: [] as string[],
  modules: [] as { id: string; viewerSlots?: object }[],
  modulesReady: true, modulesUnknown: false,
  widgets: [] as object[],
  mapMode: 'VIEW',
  formData: {} as Record<string, unknown>,
  slot: null as Record<string, unknown> | null,
  fail: null as (() => void) | null,
  mounts: 0,
  refresh: vi.fn(async () => {}), startDrawing: vi.fn(), updateFormData: vi.fn(), startModulePick: vi.fn(), resetMapMode: vi.fn(),
  info: vi.fn(), success: vi.fn(), post: vi.fn(async () => ({})),
}));

vi.mock('../WizardContext', () => ({
  useWizard: () => ({
    entityType: 'AgriParcel', formData: world.formData,
    updateFormData: world.updateFormData, setValidationError: vi.fn(), setError: vi.fn(),
  }),
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'en' }) }));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ hasAnyRole: (w: string[]) => w.some((r) => world.roles.includes(r)) }) }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({ info: world.info, success: world.success }) }));
vi.mock('@/context/ModuleContext', () => ({
  useModules: () => ({
    modules: world.modules, modulesReady: world.modulesReady, modulesUnknown: world.modulesUnknown,
    incompatibleModules: new Map(), refresh: world.refresh,
    getModuleById: (id: string) => world.modules.find((m) => m.id === id),
  }),
}));
vi.mock('@/context/SlotRegistry', () => ({
  useSlotRegistryOptional: () => ({ getVisibleWidgets: (slot: string) => (slot === 'parcel-outline' ? world.widgets : []) }),
}));
vi.mock('@/context/ViewerContext', () => {
  const viewer = () => ({
    cesiumViewer: {}, mapMode: world.mapMode, drawingType: null,
    startDrawing: world.startDrawing, startModulePick: world.startModulePick, resetMapMode: world.resetMapMode,
  });
  return { useViewer: viewer, useViewerOptional: viewer };
});
vi.mock('@/services/api', () => ({ default: { post: world.post } }));
vi.mock('@/utils/logger', () => ({ logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn() } }));
vi.mock('@/components/SlotRenderer', () => ({
  SlotRenderer: (p: { additionalProps: Record<string, unknown>; onWidgetError: () => void }) => {
    world.slot = p.additionalProps;
    world.fail = p.onWidgetError;
    const [mount] = useState(() => ++world.mounts);
    return <div data-mount={mount}>module widget</div>;
  },
}));
vi.mock('../SubdivisionFields', () => ({ SubdivisionFields: () => null }));
vi.mock('../StampTool', () => ({ StampTool: () => null }));
vi.mock('../ArrayTool', () => ({ ArrayTool: () => null }));
vi.mock('../LineTool', () => ({ LineTool: () => null }));
vi.mock('../AssetBrowser', () => ({ AssetBrowser: () => null }));

import { StepGeometry } from '../steps/StepGeometry';
import { PREPARING_LIMIT_MS } from '../useTouchParcel';

type Props = ComponentProps<typeof StepGeometry>;
const placement = { mode: 'single', stampedInstances: [] } as unknown as Props['placementState'];
const onParcelCreated = vi.fn();
const ui = () => <StepGeometry placementState={placement} dispatchPlacement={vi.fn()} onParcelCreated={onParcelCreated} />;
const button = (name: string) => screen.queryByRole('button', { name });
const slot = () => world.slot as unknown as ParcelOutlineSlotProps;
const LINK = 'wizard.outline.draw';
const BOX = 'wizard.geometry_editor.start_drawing';

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  Object.assign(world, {
    roles: ['TenantAdmin'], modules: [], modulesReady: true, modulesUnknown: false, widgets: [], mapMode: 'VIEW', slot: null, fail: null, mounts: 0,
    formData: { macroCategory: 'assets', name: 'North field', geometry: null, geometryType: 'Polygon', isSubdivision: false },
  });
});
afterEach(() => vi.useRealTimers());

/** Drawing is there in every case, and it works. */
function drawsWith(name: string) {
  fireEvent.click(button(name)!);
  expect(world.startDrawing).toHaveBeenCalledTimes(1);
  expect(world.startDrawing.mock.calls[0][0]).toBe('Polygon');
}

describe('without the module', () => {
  it('an administrator can activate it here, and drawing is second', async () => {
    render(ui());
    expect(screen.getByText('wizard.outline.touch')).toBeTruthy();
    expect(button(BOX)).toBeNull();
    await act(async () => { fireEvent.click(button('wizard.outline.activate')!); });
    expect(world.post.mock.calls).toEqual([[`/api/modules/${MODULE}/toggle`, { enabled: true }]]);
    expect(world.refresh).toHaveBeenCalledTimes(1);
    drawsWith(LINK);
  });

  it('anyone else sees the option and whom to ask; drawing keeps its place', () => {
    world.roles = ['Farmer'];
    render(ui());
    expect(screen.getByText('wizard.outline.touch')).toBeTruthy();
    expect(screen.getByText('wizard.outline.ask_admin')).toBeTruthy();
    expect(button('wizard.outline.activate')).toBeNull();
    drawsWith(BOX);
  });

  it('a list that could not be read is never "activate it"', () => {
    world.modulesUnknown = true;
    render(ui());
    expect(screen.getByText('activate_module.unavailable')).toBeTruthy();
    expect(button('wizard.outline.activate')).toBeNull();
    expect(button('retry')).toBeTruthy();
    drawsWith(BOX);
  });

  it('says nothing while the list is on its way', () => {
    world.modulesReady = false;
    render(ui());
    expect(screen.queryByText('wizard.outline.touch')).toBeNull();
    drawsWith(BOX);
  });
});

describe('with the module active', () => {
  it('waits for its widget, then says it did not come and lets the person try again', () => {
    world.modules = [{ id: MODULE }];
    render(ui());
    expect(screen.getByText('wizard.outline.preparing')).toBeTruthy();
    act(() => { vi.advanceTimersByTime(PREPARING_LIMIT_MS - 1); });
    expect(screen.queryByText('activate_module.unavailable')).toBeNull();
    act(() => { vi.advanceTimersByTime(1); });
    expect(screen.getByText('activate_module.unavailable')).toBeTruthy();
    fireEvent.click(button('retry')!);
    expect(world.refresh).toHaveBeenCalledTimes(1);
    expect(screen.getByText('wizard.outline.preparing')).toBeTruthy();
    drawsWith(LINK);
  });

  it('an older version without the widget leaves the step as it was', () => {
    world.modules = [{ id: MODULE, viewerSlots: { 'map-layer': [] } }];
    render(ui());
    act(() => { vi.advanceTimersByTime(PREPARING_LIMIT_MS * 2); });
    expect(screen.queryByText('wizard.outline.touch')).toBeNull();
    expect(screen.queryByText('wizard.outline.preparing')).toBeNull();
    drawsWith(BOX);
  });

  it('a part of another parcel is drawn: the module would not create it as a part', () => {
    world.widgets = [{}];
    world.formData = { ...world.formData, isSubdivision: true };
    render(ui());
    expect(screen.queryByText('module widget')).toBeNull();
    drawsWith(BOX);
  });
});

describe('the contract with the widget', () => {
  beforeEach(() => {
    world.modules = [{ id: MODULE, viewerSlots: {} }];
    world.widgets = [{}];
  });

  it('gets the typed name and version 1, and no geometry', () => {
    render(ui());
    expect(Object.keys(slot()).sort()).toEqual(['contract', 'onCreated', 'onDrawInstead', 'onNameChange', 'onPicking', 'suggestedName']);
    expect(slot()).toMatchObject({ contract: 1, suggestedName: 'North field' });
  });

  it('the wizard keeps the name typed in the widget, and gives it to the next one after a cancel', () => {
    world.updateFormData.mockImplementation((part: object) => { world.formData = { ...world.formData, ...part }; });
    const view = render(ui());
    act(() => { slot().onPicking(true); slot().onNameChange!('South field'); });
    expect(world.updateFormData.mock.calls).toEqual([[{ name: 'South field' }]]);
    world.mapMode = 'MODULE_PICK'; view.rerender(ui());
    const old = slot();
    world.mapMode = 'VIEW'; view.rerender(ui());
    expect(world.mounts).toBe(2);
    expect(slot().suggestedName).toBe('South field');
    act(() => old.onNameChange!('Stale'));
    expect(world.updateFormData).toHaveBeenCalledTimes(1);
  });

  it('borrows the map and gives it back once', () => {
    render(ui());
    act(() => { slot().onPicking(true); slot().onPicking(true); });
    expect(world.startModulePick).toHaveBeenCalledTimes(1);
    act(() => { slot().onPicking(false); slot().onPicking(false); });
    expect(world.resetMapMode).toHaveBeenCalledTimes(1);
  });

  it('gives the map back if it goes away while picking, and not otherwise', () => {
    const first = render(ui());
    first.unmount();
    expect(world.resetMapMode).not.toHaveBeenCalled();
    const second = render(ui());
    act(() => slot().onPicking(true));
    second.unmount();
    expect(world.resetMapMode).toHaveBeenCalledTimes(1);
  });

  it('goes to drawing and says why, except when the person chose it', () => {
    render(ui());
    act(() => slot().onDrawInstead('user'));
    expect(world.info).not.toHaveBeenCalled();
    act(() => slot().onDrawInstead('outside'));
    act(() => slot().onDrawInstead('unavailable'));
    expect(world.info.mock.calls).toEqual([['wizard.outline.outside'], ['wizard.outline.no_answer']]);
    expect(world.startDrawing).toHaveBeenCalledTimes(3);
  });

  it('a late "no longer picking" does not stop the drawing', () => {
    render(ui());
    act(() => slot().onPicking(true));
    act(() => { slot().onDrawInstead('user'); slot().onPicking(false); });
    expect(world.startDrawing).toHaveBeenCalledTimes(1);
    expect(world.resetMapMode).not.toHaveBeenCalled();
  });

  it('a widget that breaks with the map in its hands gives it back, says so and leaves drawing', () => {
    render(ui());
    act(() => slot().onPicking(true));
    act(() => world.fail!());
    expect(world.resetMapMode).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('module widget')).toBeNull();
    expect(screen.getByText('activate_module.unavailable')).toBeTruthy();
    drawsWith(LINK);
    fireEvent.click(button('retry')!);
    expect(screen.getByText('module widget')).toBeTruthy();
    expect(world.refresh).not.toHaveBeenCalled();
  });

  it('starts the widget again when the person cancels from the map, and ignores what the old one still says', () => {
    const view = render(ui());
    act(() => slot().onPicking(true));
    world.mapMode = 'MODULE_PICK'; view.rerender(ui());
    const old = slot();
    world.mapMode = 'VIEW'; view.rerender(ui());
    expect(world.mounts).toBe(2);
    world.startModulePick.mockClear();
    act(() => { old.onPicking(true); old.onPicking(false); old.onDrawInstead('unavailable'); });
    expect(world.startModulePick).not.toHaveBeenCalled();
    expect(world.startDrawing).not.toHaveBeenCalled();
    const parcel = { id: 'urn:ngsi-ld:AgriParcel:acme:p2', name: 'Late' };
    act(() => old.onCreated(parcel));
    expect(onParcelCreated.mock.calls).toEqual([[parcel]]);
  });

  it('keeps the same widget when the module itself gives the map back', () => {
    const view = render(ui());
    act(() => slot().onPicking(true));
    world.mapMode = 'MODULE_PICK'; view.rerender(ui());
    act(() => slot().onPicking(false));
    world.mapMode = 'VIEW'; view.rerender(ui());
    expect(world.mounts).toBe(1);
  });

  it('reports the parcel once, with the map already back', () => {
    render(ui());
    act(() => slot().onPicking(true));
    const parcel = { id: 'urn:ngsi-ld:AgriParcel:acme:p1', name: 'North field' };
    act(() => { slot().onCreated(parcel); slot().onCreated(parcel); });
    expect(onParcelCreated.mock.calls).toEqual([[parcel]]);
    expect(world.resetMapMode).toHaveBeenCalledTimes(1);
  });
});
