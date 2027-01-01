/** The viewer menu: opened and closed by touch where there is no mouse; with a mouse, as it was. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { ViewerHeader } from '../ViewerHeader';
import { MENU_BY_TOUCH_QUERY } from '@/context/viewerPanels';

vi.mock('@/context/KeycloakAuthContext', () => ({
  useAuth: () => ({ user: { email: 'a@acme.test', roles: ['Farmer'] }, logout: vi.fn(), hasAnyRole: () => true }),
}));
vi.mock('@/context/ModuleContext', () => ({ useModules: () => ({ modules: [] }) }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k, language: 'es' }) }));
vi.mock('@/context/ThemeContext', () => ({ useTheme: () => ({ resolvedTheme: 'light', toggleTheme: vi.fn() }) }));
vi.mock('@/components/LanguageSelector', () => ({ LanguageSelector: () => <div>languages</div> }));
vi.mock('@/components/viewer/CoreLayerToggles', () => ({ default: () => <div>layer toggles</div> }));

const Path = () => <output>{useLocation().pathname}</output>;
const show = (byTouch: boolean) => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: byTouch && query === MENU_BY_TOUCH_QUERY, addEventListener: vi.fn(), removeEventListener: vi.fn(),
  }));
  render(<MemoryRouter initialEntries={['/entities']}><ViewerHeader /><Path /></MemoryRouter>);
};
/** What a browser sends for a tap: it also says the mouse came in. */
const tap = (element: Element) => { fireEvent.mouseEnter(element); fireEvent.mouseOver(element); fireEvent.click(element); };
const path = () => screen.getByRole('status').textContent;

beforeEach(() => {
  const store = new Map<string, string>();
  vi.stubGlobal('localStorage', { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => { store.set(k, v); } });
});
afterEach(() => { vi.unstubAllGlobals(); });

describe('the viewer menu by touch', () => {
  it('opens and closes with its button, without leaving the map', () => {
    show(true);
    const button = screen.getByRole('button', { name: 'openMenu' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByAltText('Nekazari')).toBeNull();
    tap(button);
    expect(screen.getByRole('button', { name: 'closeMenu' })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('link', { name: 'dashboard.title' })).toHaveAttribute('href', '/dashboard');
    tap(screen.getByRole('button', { name: 'closeMenu' }));
    expect(screen.queryByRole('link', { name: 'dashboard.title' })).toBeNull();
    expect(path()).toBe('/entities');
  });

  it('closes when touching outside or with Escape, which goes no further', () => {
    const viewerEscape = vi.fn();
    window.addEventListener('keydown', viewerEscape);
    show(true);
    tap(screen.getByRole('button', { name: 'openMenu' }));
    fireEvent.click(screen.getByTestId('viewer-menu-outside'));
    expect(screen.queryByRole('link', { name: 'dashboard.title' })).toBeNull();
    tap(screen.getByRole('button', { name: 'openMenu' }));
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(screen.getByRole('button', { name: 'openMenu' })).toHaveFocus();
    expect(viewerEscape).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(viewerEscape).toHaveBeenCalledTimes(1);
    window.removeEventListener('keydown', viewerEscape);
  });

  it('opens the layers with one touch and closes them with the next', () => {
    show(true);
    tap(screen.getByRole('button', { name: 'openMenu' }));
    tap(screen.getByRole('button', { name: 'viewer.layersSubmenuOpen' }));
    expect(screen.getByText('layer toggles')).toBeTruthy();
    tap(screen.getByRole('button', { name: 'viewer.layersSubmenuClose' }));
    expect(screen.queryByText('layer toggles')).toBeNull();
  });
});

describe('the viewer menu with a mouse', () => {
  it('still goes home with the logo and opens under the pointer', () => {
    show(false);
    expect(screen.queryByRole('button', { name: 'openMenu' })).toBeNull();
    const logo = screen.getByAltText('Nekazari').closest('button') as HTMLElement;
    const menu = document.getElementById('viewer-menu') as HTMLElement;
    expect(menu.className).toContain('pointer-events-none');
    fireEvent.mouseEnter(logo.parentElement as HTMLElement);
    expect(menu.className).not.toContain('pointer-events-none');
    fireEvent.click(logo);
    expect(path()).toBe('/dashboard');
  });
});
