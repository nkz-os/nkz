/** What a user reads says "organisation", never the internal word for it, in the six languages. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const KEYS = [
  'activation.creating_tenant', 'settings.subtitle', 'settings.tenant_id', 'settings.copy_tenant_id', 'settings.tenant_profile',
  'settings.users.no_users', 'settings.users.load_error', 'settings.module_visibility.subtitle', 'settings.module_visibility.no_modules',
  'settings.module_visibility.platform_admin_hint', 'settings.copernicus.read_only', 'dashboard.plan.description',
  'dashboard.tenant_info.tenant_label', 'sensors.profiles_initialized',
];

describe('organisation wording', () => {
  it.each(['es', 'en', 'ca', 'eu', 'fr', 'pt'])('%s', (locale) => {
    const all = JSON.parse(readFileSync(resolve(__dirname, `../../public/locales/${locale}/common.json`), 'utf8'));
    for (const key of KEYS) {
      const text = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)[part], all) as string;
      expect(typeof text).toBe('string');
      expect(text.replace(/\{\{\w+\}\}/g, '')).not.toMatch(/tenant/i);
    }
  });
});
