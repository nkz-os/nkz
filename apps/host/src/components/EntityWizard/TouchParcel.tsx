import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import type { ParcelOutlineSlotProps } from '@nekazari/sdk';
import { SlotRenderer } from '@/components/SlotRenderer';
import { ActivateModuleHere } from '@/components/modules/ActivateModuleHere';
import { useI18n } from '@/context/I18nContext';
import { useToastContext } from '@/context/ToastContext';
import { useViewer } from '@/context/ViewerContext';
import { LAND_REGISTRY_MODULE_ID, type TouchParcelOffer } from './useTouchParcel';

interface TouchParcelProps {
  touch: TouchParcelOffer;
  /** What the person already typed as the name. */
  name?: string;
  onName: (name: string) => void;
  onDraw: () => void;
  onCreated?: (parcel: { id: string; name: string }) => void;
}

/**
 * The first way to make a parcel: touching it on the map. A module does it and creates the parcel;
 * the host lends the map, steps aside and takes the person to drawing when the module cannot help.
 */
export function TouchParcel({ touch, name, onName, onDraw, onCreated }: TouchParcelProps) {
  const { t } = useI18n();
  const toast = useToastContext();
  const { mapMode, startModulePick, resetMapMode } = useViewer();
  // Read at the time of the call: a module may keep the first functions it was given.
  const now = useRef({ t, toast, onName, onDraw, onCreated, startModulePick, resetMapMode });
  now.current = { t, toast, onName, onDraw, onCreated, startModulePick, resetMapMode };
  const picking = useRef(false);
  const created = useRef(false);
  // Each mount of the widget is a session: what an old one still says about the map is ignored.
  const [session, setSession] = useState(0);
  const live = useRef(session);
  live.current = session;
  const [failed, setFailed] = useState(false);

  const release = useCallback(() => {
    if (!picking.current) return;
    picking.current = false;
    now.current.resetMapMode();
  }, []);

  const contract = useMemo<Omit<ParcelOutlineSlotProps, 'suggestedName'>>(() => ({
    contract: 1,
    onNameChange: (typed) => {
      if (session === live.current) now.current.onName(typed);
    },
    onPicking: (active) => {
      if (session !== live.current) return;
      if (!active) release();
      else if (!picking.current) {
        picking.current = true;
        now.current.startModulePick();
      }
    },
    onDrawInstead: (reason) => {
      if (session !== live.current) return;
      // Drawing takes the map over: a late "no longer picking" must not stop it.
      picking.current = false;
      if (reason !== 'user') {
        now.current.toast.info(now.current.t(reason === 'outside' ? 'wizard.outline.outside' : 'wizard.outline.no_answer'));
      }
      now.current.onDraw();
    },
    // Whatever session it comes from, the parcel exists.
    onCreated: (parcel) => {
      if (created.current) return;
      created.current = true;
      release();
      now.current.onCreated?.(parcel);
    },
  }), [session, release]);

  // The map left the module's hands from outside (the host's own "cancel"): the widget starts again.
  const lastMode = useRef(mapMode);
  useEffect(() => {
    const left = lastMode.current === 'MODULE_PICK' && mapMode !== 'MODULE_PICK';
    lastMode.current = mapMode;
    if (!left || !picking.current) return;
    picking.current = false;
    setSession((n) => n + 1);
  }, [mapMode]);

  // The widget went away while it held the map: give the map back.
  const ready = touch.state === 'ready';
  useEffect(() => (ready ? release : undefined), [ready, release]);

  const onWidgetError = useCallback(() => {
    release();
    setFailed(true);
  }, [release]);
  const tryAgain = () => {
    setFailed(false);
    setSession((n) => n + 1);
  };

  if (touch.state === 'none') return null;
  if (ready && !failed) {
    return (
      <SlotRenderer
        key={session}
        slot="parcel-outline"
        additionalProps={{ ...contract, suggestedName: name || undefined }}
        onWidgetError={onWidgetError}
      />
    );
  }

  return (
    <section className="space-y-2 rounded-xl border border-nkz-border bg-nkz-surface p-4">
      <h4 className="font-semibold text-nkz-text-primary">{t('wizard.outline.touch')}</h4>
      <p className="text-sm text-nkz-text-secondary">{t('wizard.outline.source')}</p>
      {touch.state === 'preparing' && (
        <p role="status" className="flex items-center gap-2 text-sm text-nkz-text-secondary">
          <Loader2 className="w-4 h-4 animate-spin" />{t('wizard.outline.preparing')}
        </p>
      )}
      {(touch.state === 'late' || ready) && (
        <div role="status" className="flex flex-col items-start gap-2 text-sm text-nkz-text-secondary">
          <p>{t('activate_module.unavailable')}</p>
          <Button type="button" variant="secondary" size="sm" onClick={ready ? tryAgain : touch.retry}>{t('retry')}</Button>
        </div>
      )}
      {touch.state === 'inactive' && (
        <ActivateModuleHere
          moduleId={LAND_REGISTRY_MODULE_ID}
          texts={{
            action: t('wizard.outline.activate'),
            askAdmin: t('wizard.outline.ask_admin'),
            done: t('wizard.outline.activated'),
          }}
        />
      )}
    </section>
  );
}
