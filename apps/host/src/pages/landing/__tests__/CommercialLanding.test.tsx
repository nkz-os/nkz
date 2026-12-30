/** The configured landing speaks to organisations, shows no fixed figures and follows the theme in its light sections. */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const navigate = vi.fn();
const login = vi.fn().mockResolvedValue(undefined);
const toggleTheme = vi.fn();

vi.mock('react-router-dom', () => ({ useNavigate: () => navigate }));
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (key: string) => key, setLanguage: vi.fn(), language: 'es', supportedLanguages: { es: 'Español', en: 'English' } }),
}));
vi.mock('@/context/KeycloakAuthContext', () => ({ useAuth: () => ({ login, isAuthenticated: false }) }));
vi.mock('@/context/CookieConsentContext', () => ({ useCookieConsent: () => ({ openPreferences: vi.fn() }) }));
vi.mock('@/context/ThemeContext', () => ({ useTheme: () => ({ theme: 'light', resolvedTheme: 'light', toggleTheme, setTheme: vi.fn() }) }));
vi.mock('@/components/CookieBanner', () => ({ CookieBanner: () => null }));
vi.mock('@/components/pricing/PricingCards', () => ({ PricingCards: () => null }));
vi.mock('@/components/partners/PartnerLogos', () => ({ PartnerLogos: () => null }));
vi.mock('@/components/attribution/NkzAttribution', () => ({ NkzAttribution: () => <span>attribution</span> }));

import { CommercialLanding } from '../CommercialLanding';

const LOCALES = ['es', 'en', 'ca', 'eu', 'fr', 'pt'];
const common = (locale: string) =>
  JSON.parse(readFileSync(resolve(__dirname, `../../../../public/locales/${locale}/common.json`), 'utf8'));
const landingTexts = (locale: string): Record<string, string> => common(locale).landing_v2;

describe('CommercialLanding', () => {
  beforeEach(() => { navigate.mockClear(); login.mockClear(); toggleTheme.mockClear(); });

  it('has one main heading, the attribution and no figures band', () => {
    render(<CommercialLanding />);
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    expect(screen.getByText('attribution')).toBeTruthy();
    expect(screen.queryByText('127')).toBeNull();
    expect(screen.queryByText('3.2M')).toBeNull();
  });

  it('registering goes to sign-up from the three places', () => {
    render(<CommercialLanding />);
    for (const name of ['landing_v2.hero_cta_primary', 'landing_v2.opencore_cloud_cta', 'landing_v2.cta_final_primary']) {
      fireEvent.click(screen.getByRole('button', { name }));
    }
    expect(navigate.mock.calls).toEqual([['/register'], ['/register'], ['/register']]);
  });

  it('sign in starts the session flow and the theme button switches the theme', () => {
    render(<CommercialLanding />);
    fireEvent.click(screen.getByRole('button', { name: 'landing_v2.sign_in' }));
    expect(login).toHaveBeenCalledWith(true);
    fireEvent.click(screen.getByRole('button', { name: 'theme.toggle_aria' }));
    expect(toggleTheme).toHaveBeenCalledTimes(1);
  });

  it.each(LOCALES)('%s: the landing says organisation, never tenant', (locale) => {
    const texts = landingTexts(locale);
    for (const [key, value] of Object.entries(texts)) {
      expect(`${key}: ${value}`).not.toMatch(/tenant/i);
    }
    expect(JSON.stringify(common(locale).landing.pricing)).not.toMatch(/tenant|locataire/i);
    for (const key of ['hero_h1', 'hero_sub', 'hero_cta_primary', 'cta_final_h2', 'cta_final_primary', 'opencore_cloud_cta']) {
      expect(texts[key]?.length ?? 0).toBeGreaterThan(5);
    }
  });

  it('light sections paint with the theme only', () => {
    for (const file of ['ProductAnchor', 'OpenCoreSection', 'EcosystemModules', 'OpenStandards']) {
      const source = readFileSync(resolve(__dirname, `../blocks/${file}.tsx`), 'utf8');
      expect(source).not.toMatch(/(?:bg|text|border)-\[(?:#|rgba)/);
      expect(source).not.toMatch(/\b(?:bg|text|border)-(?:white|black|gray|green)(?:-\d+)?\b/);
    }
  });
});
