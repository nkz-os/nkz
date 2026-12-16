import { useEffect, useMemo, useState } from 'react';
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
  /** What comes only with the window's `arrive` event: the crop's products, the used ones, or a catalogue without `gone`. */
  late?: 'coverage' | 'used' | 'catalogue';
  gone?: string;
  /** Inside a dialog that cuts what overflows and closes with Escape, as the modules' are. */
  dialog?: boolean;
}

const { es } = productPickerLocales;

const text = (key: string, params: Record<string, string | number> = {}) => {
  const value = key.replace(/^productPicker\./, '').split('.').reduce((n: any, k) => n?.[k], es) as string | undefined;
  return (value ?? key).replace(/{{(\w+)}}/g, (_, name) => String(params[name]));
};

const arrival = () => new Promise<void>((resolve) => { window.addEventListener('arrive', () => resolve(), { once: true }); });

/** A form as a module makes it, over a server that answers from the real register. */
export function Harness({ initial = { name: '', number: '' }, failures = 0, delay = 0, crop, coverage, late, gone, used, dialog }: HarnessProps) {
  const [value, setValue] = useState(initial);
  const [saved, setSaved] = useState('');
  const [open, setOpen] = useState(true);
  const store = useMemo(() => {
    let left = failures;
    let server = body;
    if (late === 'catalogue') {
      void arrival().then(() => {
        server = { ...body, version: 'next', productos: body.productos.filter((p) => p[0] !== gone) };
        void made.refresh();
      });
    }
    const made: CatalogueStore = new CatalogueStore({
      catalogue: async (version) => {
        await new Promise((r) => { setTimeout(r, delay); });
        if (left > 0) { left -= 1; throw new Error('down'); }
        return version === server.version ? { formato: 1, version, sin_cambios: true } : server;
      },
      coverage: async () => {
        if (late === 'coverage') await arrival();
        return { version: body.version, cultivo_reconocido: true, autorizados: [], dudosos: [], ...coverage };
      },
    }, browserStorage);
    return made;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const catalogue = useCatalogue(store);
  const [usedNow, setUsedNow] = useState(late === 'used' ? undefined : used);
  useEffect(() => { if (late === 'used') void arrival().then(() => setUsedNow(used)); }, [late, used]);
  const standing = useCoverage(store, crop);
  if (!open) return <p>dialog closed</p>;
  const form = (
    <div>
      <ProductPicker id="product" label="Producto" value={value} onChange={setValue} catalogue={catalogue} onRetry={store.refresh}
        coverage={standing} used={usedNow} t={text} required={{ number: true }} />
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
