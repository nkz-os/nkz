/** Parcel panels, the assets list header and the registration steps speak through the translations. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const source = (file: string) => readFileSync(resolve(__dirname, `../../${file}`), 'utf8');
const texts = (locale: string) =>
  JSON.parse(readFileSync(resolve(__dirname, `../../../public/locales/${locale}/common.json`), 'utf8'));

describe('texts that were fixed in the pages', () => {
  it.each([
    ['components/parcels/ParcelAgroStatusDetail.tsx', ['Cargando estado agronómico', 'Sin datos agronómicos'], ['parcelAgroStatus.loading', 'parcelAgroStatus.empty']],
    ['components/parcels/ParcelDetailsPanel.tsx', ['Parcela sin nombre', 'title="Cerrar"'], ['parcelDetails.unnamed']],
    ['components/AssetManager/AssetManagerGrid.tsx', ['Nombre {render', 'Tipo {render', 'Estado {render', 'Ubicación {render'],
      ['entities.assets.column_name', 'entities.assets.column_type', 'entities.assets.column_status', 'entities.assets.column_location']],
    ['pages/register/StepIndicator.tsx', ['aria-label="Progress"'], ['registration.steps_label']],
  ])('%s uses the translations', (file, gone, keys) => {
    const code = source(file);
    for (const fixed of gone) expect(code).not.toContain(fixed);
    for (const key of keys) expect(code).toContain(`t('${key}')`);
  });

  it.each(['es', 'en', 'ca', 'eu', 'fr', 'pt'])('%s has every one of them', (locale) => {
    const all = texts(locale);
    for (const value of [
      all.parcelAgroStatus.loading, all.parcelAgroStatus.empty, all.parcelDetails.unnamed, all.registration.steps_label,
      all.entities.assets.column_name, all.entities.assets.column_type, all.entities.assets.column_status, all.entities.assets.column_location,
    ]) expect(typeof value === 'string' && value.trim() !== '').toBe(true);
  });
});
