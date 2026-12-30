/** The parcel form, the module failure notice and the map notices speak through the translations. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import i18n from 'i18next';

const { notify } = vi.hoisted(() => ({ notify: vi.fn() }));
vi.mock('@/hooks/useNotification', () => ({ useNotification: () => ({ showNotification: notify }) }));
vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => (params ? `${key} ${JSON.stringify(params)}` : key) }),
}));
vi.mock('@/utils/logger', () => ({ logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() } }));

import { ParcelForm } from '../parcels/ParcelForm';
import { ModuleErrorBoundary } from '../ModuleErrorBoundary';

const LOCALES = ['es', 'en', 'ca', 'eu', 'fr', 'pt'];
const texts = (locale: string) =>
  JSON.parse(readFileSync(resolve(__dirname, `../../../public/locales/${locale}/common.json`), 'utf8')) as Record<string, Record<string, string>>;
const SPANISH = /[áéíóúñ¿¡]|Parcela|Cultivo|Cancelar|Notas|Municipio/;

afterEach(() => { cleanup(); vi.restoreAllMocks(); notify.mockReset(); });

describe('ParcelForm', () => {
  const square = { type: 'Polygon', coordinates: [[[0, 0], [0, 0.001], [0.001, 0.001], [0.001, 0], [0, 0]]] };

  it.each(['create', 'edit'] as const)('has no fixed text in %s mode', (mode) => {
    const { container } = render(
      <ParcelForm mode={mode} geometry={square} onSave={vi.fn()} onCancel={vi.fn()}
        initialData={{ cadastralReference: 'REF-1', municipality: 'Town', province: 'Shire' } as never} />);
    const shown = [container.textContent ?? '', ...[...container.querySelectorAll('[placeholder]')].map(e => e.getAttribute('placeholder') ?? '')].join(' ');
    expect(shown).not.toMatch(SPANISH);
    expect(shown).toContain(mode === 'create' ? 'parcel_form.title_create' : 'parcel_form.title_edit');
    expect(shown).toContain(mode === 'create' ? 'parcel_form.create' : 'parcel_form.save');
    expect(shown).toContain('parcel_form.area_value');
  });

  it('asks for the outline while there is none, and for the crop in the language in use', () => {
    const onSave = vi.fn();
    const { container } = render(<ParcelForm mode="create" geometry={null} onSave={onSave} onCancel={vi.fn()} initialData={null} />);
    expect(screen.getByText('parcel_form.geometry_missing')).toBeTruthy();
    fireEvent.submit(container.querySelector('form') as HTMLFormElement);
    expect(notify).toHaveBeenCalledWith({ type: 'error', message: 'parcel_form.crop_required' });
    expect(onSave).not.toHaveBeenCalled();
  });
});

describe('ModuleErrorBoundary', () => {
  const Broken = (): never => { throw new Error('boom at https://app.test/assets/x.js'); };

  it('names the module by its name, in the language in use, and never by its internal id', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.spyOn(i18n, 't').mockImplementation(((key: string, options: Record<string, unknown>) =>
      `${key}${options?.module ? ` [${String(options.module)}]` : ''}`) as never);
    const { container } = render(<ModuleErrorBoundary moduleId="internal-module-id" moduleName="Weather"><Broken /></ModuleErrorBoundary>);

    expect(screen.getByText('error_pages.module_title [Weather]')).toBeTruthy();
    expect(screen.getByText('error_pages.module_message')).toBeTruthy();
    expect(screen.getByText('retry')).toBeTruthy();
    expect(screen.getByText('error_pages.module_hide')).toBeTruthy();
    expect(container.textContent).not.toContain('internal-module-id');
  });
});

describe('texts of this batch in the six languages', () => {
  it.each(LOCALES)('%s keeps the placeholders the pages fill in', (locale) => {
    const all = texts(locale);
    expect(all.parcel_form.area_value).toContain('{{area}}');
    expect(all.error_pages.module_title).toContain('{{module}}');
    for (const key of ['webgl_step_address', 'webgl_gpu']) expect(all.map[key]).toContain('{{code}}');
    expect(all.map.webgl_step_set).toContain('{{code}}');
    expect(all.map.webgl_step_set).toContain('{{value}}');
    expect(all.error_pages.module_message).not.toContain('{{');
  });

  it('the map and the weather widget have none of the sentences that were fixed', () => {
    const source = (file: string) => readFileSync(resolve(__dirname, `../${file}`), 'utf8');
    const map = source('CesiumMap.tsx');
    for (const fixed of ['Seleccionar capas', 'Mapa Base', 'Modelo de Elevación', 'Mapa 3D no disponible', 'Pantalla completa', 'relieve 3D', 'Imágenes satelitales'])
      expect(map).not.toContain(fixed);
    expect(source('WeatherWidget.tsx')).not.toContain('Previsión no disponible');
  });
});
