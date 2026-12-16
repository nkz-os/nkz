import { useMemo, useState } from 'react';
import body from '../fixtures/catalogue.json';
import { CatalogueStore, productPickerLocales, type ProductValue, type UsedProduct } from '../src';
import { ProductPicker, browserStorage, useCatalogue, useCoverage } from '../src/react';

export interface HarnessProps {
  initial?: ProductValue;
  /** How the server answers: it fails the first `failures` times. */
  failures?: number;
  /** Milliseconds the catalogue takes. */
  delay?: number;
  crop?: string;
  coverage?: { autorizados: string[]; dudosos: string[] };
  used?: UsedProduct[];
  /** Inside a dialog that cuts what overflows and closes with Escape, as the modules' are. */
  dialog?: boolean;
}

const { es } = productPickerLocales;

const text = (key: string, params: Record<string, string | number> = {}) => {
  const value = key.replace(/^productPicker\./, '').split('.').reduce((n: any, k) => n?.[k], es) as string | undefined;
  return (value ?? key).replace(/{{(\w+)}}/g, (_, name) => String(params[name]));
};

/** A form as a module makes it, over a server that answers from the real register. */
export function Harness({ initial = { name: '', number: '' }, failures = 0, delay = 0, crop, coverage, used, dialog }: HarnessProps) {
  const [value, setValue] = useState(initial);
  const [saved, setSaved] = useState('');
  const [open, setOpen] = useState(true);
  const store = useMemo(() => {
    let left = failures;
    return new CatalogueStore({
      catalogue: async (version) => {
        await new Promise((r) => { setTimeout(r, delay); });
        if (left > 0) { left -= 1; throw new Error('down'); }
        return version === body.version ? { formato: 1, version, sin_cambios: true } : body;
      },
      coverage: async () => ({ version: body.version, cultivo_reconocido: true, autorizados: [], dudosos: [], ...coverage }),
    }, browserStorage);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const catalogue = useCatalogue(store);
  const standing = useCoverage(store, crop);
  if (!open) return <p>dialog closed</p>;
  const form = (
    <div>
      <ProductPicker id="product" label="Producto" value={value} onChange={setValue} catalogue={catalogue} onRetry={store.refresh}
        coverage={standing} used={used} t={text} required={{ number: true }} />
      <label>Dosis <input id="dose" /></label>
      <button type="button" onClick={() => setSaved(JSON.stringify(value))}>Guardar</button>
      <button type="button" onClick={() => setValue({ name: '', number: '' })}>Vaciar</button>
      <output data-testid="value">{JSON.stringify(value)}</output>
      <output data-testid="saved">{saved}</output>
      <output data-testid="status">{catalogue.status}</output>
    </div>
  );
  return dialog
    ? <div role="dialog" style={{ height: 320, overflow: 'auto' }} onKeyDown={(e) => { if (e.key === 'Escape') setOpen(false); }}>{form}</div>
    : form;
}
