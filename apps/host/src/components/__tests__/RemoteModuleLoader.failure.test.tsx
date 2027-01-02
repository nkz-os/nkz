/** A module page that does not load, or breaks, says so in the person's language and leaves a way out. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

const world = vi.hoisted(() => ({ loadRemote: vi.fn(), navigate: vi.fn() }));
vi.mock('@module-federation/runtime', () => ({ loadRemote: world.loadRemote }));
vi.mock('@nekazari/module-kit', () => ({
  toNKZRegistration: (def: object) => def,
  NKZProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock('react-router-dom', () => ({ useNavigate: () => world.navigate }));
vi.mock('@/context/ModuleContext', () => {
  const value = { aliasFor: (id: string) => id, applyModuleRegistration: vi.fn() };
  return { useModules: () => value };
});
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ tenantProfile: null }) }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'es' }) }));
vi.mock('@/config/localAddons', () => ({ isLocalAddon: () => false, getLocalAddon: () => null }));
vi.mock('@/utils/logger', () => ({ logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn() } }));

import { RemoteModuleLoader } from '../RemoteModuleLoader';
import type { ModuleDefinition } from '@/context/ModuleContext';

const module = {
  id: 'cue', label: 'Field book', labelI18n: { es: 'Cuaderno' }, routePath: '/cue', remoteEntry: '/modules/cue/mf-manifest.json',
} as unknown as ModuleDefinition;

beforeEach(() => vi.clearAllMocks());

async function failsInWords() {
  const alert = await screen.findByRole('alert');
  expect(alert.textContent).toContain('Cuaderno');
  expect(alert.textContent).toContain('error_pages.module_failed');
  expect(document.body.textContent).not.toMatch(/boom|Error loading|Stack trace|mf-manifest/);
  fireEvent.click(screen.getByRole('button', { name: 'error_pages.go_to_panel' }));
  expect(world.navigate).toHaveBeenCalledWith('/dashboard');
  expect(screen.getByRole('button', { name: 'retry' })).toBeTruthy();
}

describe('a module page that fails', () => {
  it('does not load', async () => {
    world.loadRemote.mockRejectedValue(new Error('boom'));
    render(<RemoteModuleLoader module={module} />);
    await failsInWords();
  });

  it('breaks while it is drawn', async () => {
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {});
    world.loadRemote.mockResolvedValue({ default: { main: () => { throw new Error('boom'); } } });
    render(<RemoteModuleLoader module={module} />);
    await failsInWords();
    quiet.mockRestore();
  });

  it('one that loads is shown as it is', async () => {
    world.loadRemote.mockResolvedValue({ default: { main: () => <p>field book page</p> } });
    render(<RemoteModuleLoader module={module} />);
    expect(await screen.findByText('field book page')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
