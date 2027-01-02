import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { useViewer } from '@/context/ViewerContext';

/**
 * While a module holds the map, the host keeps its own way out: the wizard is hidden on a phone,
 * and the module's bar may never come.
 */
export function ModulePickBar() {
  const { t } = useI18n();
  const { mapMode, resetMapMode } = useViewer();
  if (mapMode !== 'MODULE_PICK') return null;
  return (
    <div className="absolute top-20 left-1/2 z-50 flex w-max max-w-[min(28rem,calc(100vw-2rem))] -translate-x-1/2 transform items-center gap-3 rounded-lg border border-nkz-border bg-nkz-surface px-4 py-2 shadow-lg">
      <p role="status" className="text-sm font-medium text-nkz-text-primary">{t('wizard.outline.touch')}</p>
      <Button type="button" variant="secondary" size="sm" onClick={resetMapMode}>{t('cancel')}</Button>
    </div>
  );
}
