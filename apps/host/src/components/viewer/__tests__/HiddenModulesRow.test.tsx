/** A module hidden from the panel is found again at the end of the panel. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const panel = { 'context-panel': [{ id: 'p', component: 'P', priority: 1 }] } as any;
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const layersOnly = { 'layer-toggle': [{ id: 't', component: 'T', priority: 1 }] } as any;

const toggleModule = vi.fn();
let active = new Set<string>();
// eslint-disable-next-line @typescript-eslint/no-explicit-any
let modules: any[] = [];
vi.mock('@/context/ModuleContext', () => ({ useModules: () => ({ modules }) }));
vi.mock('@/context/SlotRegistry', () => ({
  useSlotRegistry: () => ({ isModuleActive: (id: string) => active.has(id), toggleModule }),
}));
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({
    t: (k: string, o?: { module?: string; n?: string }) => (o?.module ? `${k}:${o.module}` : o?.n ? `${k}:${o.n}` : k),
    language: 'en',
  }),
}));
vi.mock('@/components/ModuleIcon', () => ({ ModuleIcon: () => null }));

import { HiddenModulesRow } from '../HiddenModulesRow';

beforeEach(() => {
  toggleModule.mockClear();
  modules = [
    { id: 'core', displayName: 'Core', viewerSlots: panel },
    { id: 'risk', displayName: 'Risk', viewerSlots: panel },
    { id: 'soil', displayName: 'Soil', viewerSlots: panel },
    { id: 'lidar', displayName: 'LiDAR', viewerSlots: layersOnly },
  ];
  active = new Set(['core', 'risk', 'soil', 'lidar']);
});

describe('HiddenModulesRow', () => {
  it('is not there when nothing is hidden', () => {
    const { container } = render(<HiddenModulesRow />);
    expect(container).toBeEmptyDOMElement();
  });

  it('counts the hidden modules that have a panel and brings one back', () => {
    active = new Set(['core', 'risk']); // soil (panel) and lidar (layers only) hidden
    render(<HiddenModulesRow />);
    const row = screen.getByRole('button', { name: 'viewer.modulesSection.hidden:1' });
    expect(screen.queryByText('Soil')).toBeNull();
    fireEvent.click(row);
    expect(screen.getByText('Soil')).toBeInTheDocument();
    expect(screen.queryByText('LiDAR')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'viewer.modulesSection.show:Soil' }));
    expect(toggleModule).toHaveBeenCalledWith('soil');
  });
});
