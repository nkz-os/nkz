import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';

let roles: string[];
vi.mock('@/context/KeycloakAuthContext', () => ({
  useAuth: () => ({
    hasAnyRole: (wanted: string[]) => wanted.some((role) => roles.includes(role)),
  }),
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));
const success = vi.fn();
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => ({ success }) }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn() } }));
vi.mock('@/components/Layout', () => ({ Layout: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
const post = vi.fn();
vi.mock('@/services/api', () => ({ default: { post: (...args: unknown[]) => post(...args) } }));

type List = { modules: { id: string }[]; modulesReady: boolean; modulesUnknown: boolean; incompatibleModules: Map<string, string> };
let list: List;
const refresh = vi.fn(async () => {});
vi.mock('@/context/ModuleContext', () => ({ useModules: () => ({ ...list, refresh }) }));

import { ActivateModuleHere } from '../ActivateModuleHere';
import { WeatherNotActive } from '../WeatherNotActive';

const texts = { intro: 'intro', action: 'activate it', askAdmin: 'ask', done: 'done' };
const ui = () => <ActivateModuleHere moduleId="weather" texts={texts} />;
const button = (name: string) => screen.queryByRole('button', { name });

beforeEach(() => {
  roles = ['TenantAdmin'];
  list = { modules: [{ id: 'other' }], modulesReady: true, modulesUnknown: false, incompatibleModules: new Map() };
  post.mockReset().mockResolvedValue({});
  refresh.mockReset().mockResolvedValue(undefined);
  success.mockReset();
});

describe('ActivateModuleHere', () => {
  it('an administrator activates the module once, then the list is read again', async () => {
    let answer: (v: unknown) => void = () => {};
    post.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    render(ui());
    fireEvent.click(button('activate it')!);
    const busy = button('activate_module.activating') as HTMLButtonElement;
    expect(busy.disabled).toBe(true);
    fireEvent.click(busy);
    expect(refresh).not.toHaveBeenCalled();
    await act(async () => answer({}));
    expect(post.mock.calls).toEqual([['/api/modules/weather/toggle', { enabled: true }]]);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(success).toHaveBeenCalledWith('done');
  });

  it('anyone else is told whom to ask and gets no button', () => {
    for (const role of ['Farmer', 'TechnicalConsultant']) {
      roles = [role];
      const { unmount } = render(ui());
      expect(screen.getByText('ask')).toBeTruthy();
      expect(screen.queryByRole('button')).toBeNull();
      unmount();
    }
  });

  it('a list that could not be read is "not available", never "activate it"', async () => {
    list = { ...list, modules: [], modulesUnknown: true };
    render(ui());
    expect(screen.getByText('activate_module.unavailable')).toBeTruthy();
    expect(button('activate it')).toBeNull();
    fireEvent.click(button('retry')!);
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    expect(post).not.toHaveBeenCalled();
  });

  it('a module this portal cannot run is not offered for activation', () => {
    list = { ...list, incompatibleModules: new Map([['weather', 'api']]) };
    render(ui());
    expect(button('activate it')).toBeNull();
  });

  it('renders nothing while the list loads or once the module is active', () => {
    list = { ...list, modulesReady: false };
    const { container, rerender } = render(ui());
    expect(container.innerHTML).toBe('');
    list = { ...list, modulesReady: true, modules: [{ id: 'weather' }] };
    rerender(ui());
    expect(container.innerHTML).toBe('');
  });

  it('says when the plan does not include it, and lets a failure be tried again', async () => {
    post.mockRejectedValueOnce({ response: { status: 403, data: { action_required: 'upgrade_plan' } } });
    render(ui());
    fireEvent.click(button('activate it')!);
    expect((await screen.findByRole('alert')).textContent).toBe('activate_module.other_plan');
    post.mockRejectedValueOnce({ response: { status: 503, data: { error: 'internal detail' } } });
    fireEvent.click(button('activate it')!);
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe('activate_module.failed. failure.unavailable'));
    expect(refresh).not.toHaveBeenCalled();
    expect(success).not.toHaveBeenCalled();
    expect((button('activate it') as HTMLButtonElement).disabled).toBe(false);
  });
});

describe('WeatherNotActive', () => {
  it('only says "not active" when that is known', () => {
    const { rerender } = render(<WeatherNotActive />);
    expect(screen.getByRole('heading').textContent).toBe('activate_module.weather.title');
    list = { ...list, modulesUnknown: true };
    rerender(<WeatherNotActive />);
    expect(screen.getByRole('heading').textContent).toBe('activate_module.weather.name');
  });
});
