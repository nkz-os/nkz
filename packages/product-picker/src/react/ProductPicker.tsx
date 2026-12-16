/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

import { memo, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import type { Product, UsedProduct } from '../catalogue';
import {
  choose, clear, leave, noticesOf, openField, recognise, typeName, typeNumber, undoRemoval, type FieldState, type Notice, type ProductValue,
} from '../field';
import { MIN_QUERY, cropStanding, search, type Found, type Group } from '../search';
import type { CatalogueState, CoverageState } from '../store';

type Translate = (key: string, params?: Record<string, string | number>) => string;

export interface ProductPickerProps {
  /** Id of the name input; the number's is `<id>-number`. */
  id: string;
  label: string;
  value: ProductValue;
  onChange: (value: ProductValue) => void;
  catalogue: CatalogueState;
  onRetry: () => void;
  coverage?: CoverageState;
  used?: UsedProduct[];
  /** The module's `t`; the keys are those of `productPickerLocales` under `productPicker`. */
  t: Translate;
  /** What the form asks for: marks the labels, checks nothing. */
  required?: { name?: boolean; number?: boolean };
  maxLength?: number;
  disabled?: boolean;
  /** Classes of the labels, when the form's own look different. */
  labelClassName?: string;
}

const LABEL = 'text-xs font-medium text-nkz-text-muted';
const INPUT = 'block w-full rounded-md border border-nkz-border bg-nkz-surface px-2 py-1.5 text-sm text-nkz-text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-nkz-accent-base disabled:opacity-50';
const ACTION = 'text-xs font-medium text-nkz-accent-strong underline disabled:opacity-50';
const NOTE = 'text-xs text-nkz-text-muted';

const DAY = new Intl.DateTimeFormat(undefined, { timeZone: 'UTC' });
const day = (iso: string): string => {
  const date = new Date(`${iso}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? iso : DAY.format(date);
};

const NO_COVERAGE: CoverageState = { status: 'none', coverage: null };
const NO_PRODUCTS: UsedProduct[] = [];
const NO_RESULTS: Found = { groups: [], total: 0, shown: 0 };

/**
 * Whether a button or a finger is down anywhere on the page, and what to do once it is up. Leaving the field closes
 * its list and may show a notice: done between the press and the release, the button pressed moves and loses its click.
 */
function usePress(): { isDown: () => boolean; afterRelease: (act: () => void) => void } {
  const press = useRef<{ down: boolean; timer: ReturnType<typeof setTimeout> | undefined; waiting: (() => void)[] }>({ down: false, timer: undefined, waiting: [] });
  useEffect(() => {
    const p = press.current;
    const down = () => { clearTimeout(p.timer); p.down = true; };
    // After the click, which comes right behind the release.
    const up = () => {
      clearTimeout(p.timer);
      p.timer = setTimeout(() => { p.down = false; p.waiting.splice(0).forEach((act) => act()); }, 0);
    };
    const downs = ['pointerdown', 'mousedown'];
    const ups = ['pointerup', 'mouseup', 'pointercancel', 'dragend'];
    downs.forEach((e) => document.addEventListener(e, down, true));
    ups.forEach((e) => document.addEventListener(e, up, true));
    return () => {
      clearTimeout(p.timer);
      downs.forEach((e) => document.removeEventListener(e, down, true));
      ups.forEach((e) => document.removeEventListener(e, up, true));
    };
  }, []);
  return { isDown: () => press.current.down, afterRelease: (act) => { press.current.waiting.push(act); } };
}

/** A finger's click comes after its release: later than this, there was none. */
const CLICK_WAIT_MS = 500;

/** What the register says of a product, in words: never only a colour, and never a verdict. */
function facts(product: Product, standing: Group, t: Translate): string {
  if (!product.state) return t('productPicker.state.unknown');
  const known = ['autorizado', 'cancelado', 'suspendido'].includes(product.state);
  return [
    known ? t(`productPicker.state.${product.state}`) : product.state,
    product.state !== 'autorizado' && product.saleLimit ? t('productPicker.state.saleLimit', { date: day(product.saleLimit) }) : '',
    standing === 'unlisted' || standing === 'doubtful' ? t(`productPicker.state.${standing}`) : '',
  ].filter(Boolean).join(' · ');
}

export function ProductPicker(props: ProductPickerProps): ReactNode {
  const { id, label, value, t, required = {}, maxLength = 200, disabled, labelClassName = LABEL } = props;
  const catalogue = props.catalogue.catalogue;
  const coverageState = props.coverage ?? NO_COVERAGE;
  const { coverage } = coverageState;
  const used = props.used ?? NO_PRODUCTS;
  const listId = useId();
  const noticeId = useId();
  const input = useRef<HTMLInputElement>(null);
  const change = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [field, setField] = useState<FieldState>(() => openField(value, catalogue));
  const [open, setOpen] = useState(false);
  // What is drawn while the press that left the field lasts; the form already has the value.
  const [held, setHeld] = useState<FieldState | null>(null);
  const press = usePress();
  const shown = held ?? field;
  // The product marked, not its place: the list is ordered again when the crop's or the used products arrive.
  const [marked, setMarked] = useState<string | null>(null);
  // Choosing and clearing swap the input and the button: the focus goes to the one that stays.
  const refocus = useRef(false);

  // The form changed the value itself (another record opened, the form emptied): start again from it.
  const inStep = field.value.name === value.name && field.value.number === value.number;
  const sent = useRef(value);
  useEffect(() => {
    if (inStep || (sent.current.name === value.name && sent.current.number === value.number)) return;
    sent.current = value;
    setField(openField(value, catalogue));
    setOpen(false);
  }, [inStep, value, catalogue]);
  useEffect(() => { setField((f) => recognise(f, catalogue)); }, [catalogue]);
  useEffect(() => {
    if (!refocus.current) return;
    refocus.current = false;
    (shown.mode === 'chosen' ? change : input).current?.focus();
  }, [shown.mode]);

  const step = (next: FieldState) => {
    setField(next);
    if (next.value.name === field.value.name && next.value.number === field.value.number) return;
    sent.current = next.value;
    props.onChange(next.value);
  };
  const close = () => { setOpen(false); setMarked(null); };
  const leaveField = () => {
    step(leave(field, catalogue));
    if (!press.isDown()) { close(); return; }
    setHeld(field);
    press.afterRelease(() => { setHeld(null); if (document.activeElement !== input.current) close(); });
  };
  const pick = (product: Product) => { refocus.current = true; step(choose(product)); close(); };

  const query = shown.value.name;
  const found = useMemo(
    () => (open && catalogue ? search({ catalogue, query, used, coverage }) : NO_RESULTS),
    [open, catalogue, query, used, coverage],
  );
  const rows = found.groups.flatMap((g) => g.products);
  const active = marked === null ? -1 : rows.findIndex((p) => p.number === marked);
  const searching = query.trim().length >= MIN_QUERY;
  const expanded = open && rows.length > 0;
  // The product a press began on (undefined: no press, as a screen reader clicks). The list ordered again under the
  // finger puts another one there: then nothing is chosen.
  const pressed = useRef<{ number: string | null } | undefined>(undefined);
  const pressRow = (target: EventTarget) => {
    const mine = { number: rows[rowOf(target)]?.number ?? null };
    pressed.current = mine;
    // Released away from the list there is no click to end it: the next click without a press must not be judged by it.
    press.afterRelease(() => setTimeout(() => { if (pressed.current === mine) pressed.current = undefined; }, CLICK_WAIT_MS));
  };
  const optionId = (index: number) => `${listId}-${index}`;
  useEffect(() => {
    if (active >= 0) list.current?.querySelector(`[data-row="${active}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!open) { setOpen(true); return; }
      const next = e.key === 'ArrowDown' ? (active + 1) % rows.length : (active <= 0 ? rows.length : active) - 1;
      if (rows.length) setMarked(rows[next]!.number);
    } else if (e.key === 'Enter') {
      const product = expanded ? rows[active] : undefined;
      if (product) { e.preventDefault(); pick(product); }
      else { step(leave(field, catalogue)); close(); }
    } else if (e.key === 'Escape' && expanded) {
      // Closes the list, not the dialog the form may be in.
      e.preventDefault();
      e.stopPropagation();
      e.nativeEvent.stopImmediatePropagation();
      close();
    }
  };

  const star = (on: boolean | undefined) => (on ? ' *' : '');
  if (shown.mode === 'chosen') {
    const product = catalogue?.byNumber.get(shown.value.number);
    return (
      <div>
        <span className={labelClassName} id={`${id}-label`}>{label}{star(required.name)}</span>
        <div role="group" aria-labelledby={`${id}-label`} id={id}
          className="mt-0.5 flex items-center gap-2 rounded-md border border-nkz-border bg-nkz-surface-sunken px-2 py-1.5">
          <div className="min-w-0 flex-1">
            <div className="text-sm font-medium text-nkz-text-primary">{shown.value.name}</div>
            <div className={NOTE}>
              {[shown.value.number, product && catalogue ? facts(product, cropStanding(product, catalogue, coverage), t) : ''].filter(Boolean).join(' · ')}
            </div>
          </div>
          <button ref={change} type="button" disabled={disabled} aria-label={`${t('productPicker.change')}: ${shown.value.name}`} title={t('productPicker.change')}
            className="flex h-11 px-4 shrink-0 items-center justify-center rounded-md text-nkz-text-muted disabled:opacity-50"
            onClick={() => { refocus.current = true; step(clear()); }}>
            <span aria-hidden="true">✕</span>
          </button>
        </div>
      </div>
    );
  }

  const notices = noticesOf(shown, catalogue);
  const failed = props.catalogue.status === 'failed';
  let index = -1;
  return (
    <div>
      <label className={labelClassName} htmlFor={id}>{label}{star(required.name)}</label>
      <input ref={input} id={id} type="text" role="combobox" autoComplete="off" spellCheck={false} disabled={disabled} maxLength={maxLength}
        aria-expanded={expanded} aria-controls={listId} aria-autocomplete="list" aria-describedby={noticeId}
        aria-activedescendant={expanded && active >= 0 ? optionId(active) : undefined}
        placeholder={t('productPicker.search')} value={shown.value.name} className={`mt-0.5 ${INPUT}`}
        onFocus={() => setOpen(true)} onClick={() => setOpen(true)}
        onChange={(e) => { step(typeName(field, e.target.value)); setOpen(true); setMarked(null); }}
        onKeyDown={onKeyDown} onBlur={leaveField} />

      {/* In the flow of the form, not over it: a dialog never cuts it. Pressing on it keeps the focus in the input. */}
      <div onMouseDown={(e) => e.preventDefault()} hidden={!expanded}
        className="mt-1 overflow-hidden rounded-md border border-nkz-border bg-nkz-surface">
        <div ref={list} id={listId} role="listbox" aria-label={t('productPicker.results')} className="max-h-64 overflow-y-auto"
          onPointerDown={(e) => pressRow(e.target)}
          onPointerCancel={() => { pressed.current = undefined; }}
          onClick={(e) => {
            const product = rows[rowOf(e.target)];
            const same = pressed.current === undefined || pressed.current.number === product?.number;
            pressed.current = undefined;
            if (product && same) pick(product);
          }}
          // Moving, not being over: the list scrolling under a still pointer must not take the row from the keyboard.
          onMouseMove={(e) => { const row = rowOf(e.target); if (row >= 0) setMarked(rows[row]?.number ?? null); }}>
          {expanded && found.groups.map(({ group, products }) => (
            <div key={group} role="group" aria-label={t(`productPicker.group.${group}`)}>
              <div aria-hidden="true" className="bg-nkz-surface-sunken px-2 py-1 text-xs font-medium text-nkz-text-muted">
                {t(`productPicker.group.${group}`)}
              </div>
              {products.map((product) => {
                index += 1;
                const row = index;
                return (
                  <Row key={product.number} id={optionId(row)} row={row} active={row === active} name={product.name}
                    detail={[product.number, product.substance, facts(product, catalogue ? cropStanding(product, catalogue, coverage) : group, t)]
                      .filter(Boolean).join(' · ')} />
                );
              })}
            </div>
          ))}
        </div>
        {catalogue && (
          <div className={`border-t border-nkz-border px-2 py-1 ${NOTE}`}>
            {found.total > found.shown && <div>{t('productPicker.more', { shown: found.shown, total: found.total })}</div>}
            <div>{t('productPicker.source', { source: catalogue.source, date: day(catalogue.date) })}</div>
          </div>
        )}
      </div>

      <div role="status" className={NOTE}>
        {props.catalogue.status === 'loading' && open && t('productPicker.loading')}
        {open && catalogue && searching && (found.total ? t('productPicker.count', { total: found.total }) : t('productPicker.none'))}
      </div>
      {failed && (
        <div className={NOTE}>
          {t('productPicker.failed')}{' '}
          <button type="button" className={ACTION} onClick={props.onRetry}>{t('productPicker.retry')}</button>
        </div>
      )}
      {props.catalogue.status === 'ready' && props.catalogue.old && (
        <div className={NOTE}>{t('productPicker.old', { date: day(props.catalogue.catalogue.date) })}</div>
      )}
      {open && coverageState.status === 'failed' && <div className={NOTE}>{t('productPicker.coverageFailed')}</div>}
      {open && coverageState.status === 'cropUnknown' && <div className={NOTE}>{t('productPicker.cropUnknown')}</div>}

      <div id={noticeId} role="status">
        {notices.map((n) => (
          <NoticeLine key={n.kind} notice={n} t={t} disabled={disabled} onUse={pick} onUndo={() => step(undoRemoval(field, catalogue))} />
        ))}
      </div>

      <label className={`mt-2 block ${labelClassName}`} htmlFor={`${id}-number`}>{t('productPicker.number')}{star(required.number)}</label>
      <input id={`${id}-number`} type="text" autoComplete="off" spellCheck={false} disabled={disabled} maxLength={maxLength}
        value={shown.value.number} className={`mt-0.5 ${INPUT}`} aria-describedby={noticeId}
        onChange={(e) => step(typeNumber(field, e.target.value))}
        onKeyDown={(e) => { if (e.key === 'Enter') step(leave(field, catalogue)); }}
        onBlur={leaveField} />
    </div>
  );
}

/** The row an event of the list comes from, or -1. */
function rowOf(target: EventTarget): number {
  const row = target instanceof Element ? target.closest('[data-row]') : null;
  return row ? Number(row.getAttribute('data-row')) : -1;
}

/** Only drawn again when what it says changes: a key keeps most rows. */
const Row = memo(function Row({ id, row, active, name, detail }: { id: string; row: number; active: boolean; name: string; detail: string }) {
  return (
    <div id={id} data-row={row} role="option" aria-selected={active}
      className={`cursor-pointer px-2 py-1.5 ${active ? 'bg-nkz-accent-soft' : ''}`}>
      <div className="text-sm text-nkz-text-primary">{name}</div>
      <div className={NOTE}>{detail}</div>
    </div>
  );
});

function NoticeLine({ notice, t, disabled, onUse, onUndo }: {
  notice: Notice; t: Translate; disabled?: boolean; onUse: (product: Product) => void; onUndo: () => void;
}) {
  const product = 'product' in notice ? notice.product : null;
  const text = notice.kind === 'numberUnknown' ? t('productPicker.notice.numberUnknown', { date: day(notice.date) })
    : notice.kind === 'numberRemoved' ? t('productPicker.notice.numberRemoved', { number: notice.number })
      : product ? t(`productPicker.notice.${notice.kind}`, { number: product.number, name: product.name })
        : t('productPicker.notice.numberMissing');
  return (
    <div className="mt-1 text-xs text-nkz-warning-strong">
      {text}{' '}
      {product && (
        <button type="button" disabled={disabled} className={ACTION} onClick={() => onUse(product)}>
          {t('productPicker.notice.use', { name: product.name })}
        </button>
      )}
      {notice.kind === 'numberRemoved' && (
        <button type="button" disabled={disabled} className={ACTION} onClick={onUndo}>{t('productPicker.notice.undo')}</button>
      )}
    </div>
  );
}
