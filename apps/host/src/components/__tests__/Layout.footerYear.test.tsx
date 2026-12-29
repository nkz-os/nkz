/** The footer of the app states the current year, not a year written once. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ user: { name: 'Ane' }, logout: vi.fn() }) }));
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (k: string, o?: Record<string, unknown>) => (o && 'year' in o ? `${k}:${o.year}` : k), language: 'en' }),
}));
vi.mock('@/context/CookieConsentContext', () => ({ useCookieConsent: () => ({ openPreferences: vi.fn() }) }));
vi.mock('@/components/Navigation', () => ({ Navigation: () => null }));
vi.mock('@/components/CookieBanner', () => ({ CookieBanner: () => null }));
vi.mock('@/components/layout/Breadcrumb', () => ({ Breadcrumb: () => null }));
vi.mock('@/components/loading/LoadingBar', () => ({ LoadingBar: () => null }));
vi.mock('@/components/attribution/NkzAttribution', () => ({ NkzAttribution: () => null }));

import { Layout } from '../Layout';

describe('Layout footer', () => {
  afterEach(() => vi.useRealTimers());

  it('shows the year of today', () => {
    vi.useFakeTimers(); vi.setSystemTime(new Date('2031-03-04T10:00:00Z'));
    render(<Layout><p>page</p></Layout>);
    expect(screen.getByText('layout.copyright:2031')).toBeTruthy();
  });
});

/** The footer text is read from the `layout` files: that is where the year placeholder has to be. */
describe('footer text in the locale files', () => {
  it.each(['es', 'en', 'ca', 'eu', 'fr', 'pt'])('%s carries the year placeholder and no fixed year', async (locale) => {
    const { readFileSync } = await import('node:fs');
    const { resolve } = await import('node:path');
    const layout = JSON.parse(readFileSync(resolve(__dirname, `../../../public/locales/${locale}/layout.json`), 'utf-8'));
    expect(layout.copyright).toContain('{{year}}');
    expect(layout.copyright).not.toMatch(/\b20\d\d\b/);
  });
});
