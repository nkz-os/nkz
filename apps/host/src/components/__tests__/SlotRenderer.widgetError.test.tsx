/** Whoever lends something to a widget is told when it breaks: drawing it, or loading it. */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const world = vi.hoisted(() => ({ widgets: [] as object[], modules: [] as object[], load: vi.fn() }));
vi.mock('@/context/SlotRegistry', () => ({ useSlotRegistryOptional: () => ({ getVisibleWidgets: () => world.widgets }) }));
vi.mock('@/context/ModuleContext', () => ({
  useModules: () => ({ modules: world.modules, aliasFor: (id: string) => id, applyModuleRegistration: vi.fn() }),
}));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ tenantProfile: null }) }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), log: vi.fn(), warn: vi.fn(), debug: vi.fn() } }));
vi.mock('@nekazari/module-kit', () => ({
  NKZProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  toNKZRegistration: (d: object) => d,
}));
vi.mock('@module-federation/runtime', () => ({ loadRemote: world.load }));

import { SlotRenderer } from '../SlotRenderer';

const Breaks = () => {
  const [broken, setBroken] = React.useState(false);
  if (broken) throw new Error('boom');
  return <button onClick={() => setBroken(true)}>touch</button>;
};

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  world.modules = [];
});

describe('SlotRenderer onWidgetError', () => {
  it('is called when a widget on screen throws, and not before', () => {
    world.widgets = [{ id: 'plots-touch', moduleId: 'plots', component: 'T', priority: 1, localComponent: Breaks }];
    const onWidgetError = vi.fn();
    render(<SlotRenderer slot="parcel-outline" onWidgetError={onWidgetError} />);
    expect(onWidgetError).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('touch'));
    expect(onWidgetError).toHaveBeenCalledTimes(1);
  });

  it('is called when the module cannot be loaded', async () => {
    world.widgets = [{ id: 'plots-touch', moduleId: 'plots', component: 'T', priority: 1 }];
    world.modules = [{ id: 'plots', remoteEntry: '/x.js' }];
    world.load.mockRejectedValue(new Error('offline'));
    const onWidgetError = vi.fn();
    render(<SlotRenderer slot="parcel-outline" onWidgetError={onWidgetError} />);
    await waitFor(() => expect(onWidgetError).toHaveBeenCalledTimes(1));
  });
});
