# @nekazari/product-picker

Pick a phytosanitary product from the official register. The compact catalogue is kept on the device and searched there:
every key answers at once, also without a connection. Name and number are chosen, kept and cleared together.

| Import | What it has |
|---|---|
| `@nekazari/product-picker` | Pure TypeScript: search and order, the rules of the field, the catalogue store, the texts. For the web and React Native. |
| `@nekazari/product-picker/react` | The web field, its hooks and the browser's copy of the catalogue. |
| `@nekazari/product-picker/cases.json` | Searches every consumer must answer alike. |
| `@nekazari/product-picker/cases-catalogue.json` | The catalogue those searches are made on. For tests only: products change every week. |

## Install

From the file of its release, with the version in full:

```bash
pnpm add https://github.com/nkz-os/nkz/releases/download/product-picker-v0.1.1/nekazari-product-picker-0.1.1.tgz
```

A push to `main` releases the version in `package.json` when it has no release yet. A released version never changes:
raise the version with every change.

## Use

It never judges a treatment: it shows what the register says, and the verdict stays on the server.

```tsx
import { CatalogueStore, productPickerLocales } from '@nekazari/product-picker';
import { ProductPicker, browserStorage, useCatalogue, useCoverage } from '@nekazari/product-picker/react';

// One per module. Both calls must reject when the answer is not a 2xx.
const store = new CatalogueStore({ catalogue: (version) => getCompact(version), coverage: (crop) => getCoverage(crop) }, browserStorage);

function Field({ value, onChange, cropId, used, t }) {
  const catalogue = useCatalogue(store);
  const coverage = useCoverage(store, cropId);
  return <ProductPicker id="product" label={t('product')} value={value} onChange={onChange} catalogue={catalogue}
    onRetry={store.refresh} coverage={coverage} used={used} t={t} />;
}
```

Merge each language of `productPickerLocales` into the module's namespace under `productPicker`. The classes are the host's:
the package ships no CSS.

## Tests

`pnpm test` runs the logic. `pnpm test:ct` runs the field in Chrome, Firefox and a phone screen
(`PW_CHROME=1` uses the Chrome installed). `fixtures/catalogue.json` holds public data:
MAPA, Registro de Productos Fitosanitarios, 2026-12-11.

## License

Apache-2.0
