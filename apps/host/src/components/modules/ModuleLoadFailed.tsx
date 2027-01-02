import { useNavigate } from 'react-router-dom';
import { AlertCircle } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

/** Stands in for the page of a module that did not load or broke. The technical detail goes to the log. */
export function ModuleLoadFailed({ title }: { title: string }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  return (
    <div role="alert" className="mx-4 rounded-2xl border border-nkz-border bg-nkz-surface p-6 py-12 text-center">
      <AlertCircle className="w-16 h-16 text-nkz-danger-strong mx-auto mb-4" />
      <h2 className="text-xl font-bold text-nkz-text-primary mb-2">{title}</h2>
      <p className="text-nkz-text-secondary mb-4">{t('error_pages.module_failed')}</p>
      <div className="flex flex-wrap justify-center gap-2">
        {/* A full reload: the browser keeps a module that failed as failed until the page is loaded again. */}
        <Button onClick={() => window.location.reload()}>{t('retry')}</Button>
        <Button variant="secondary" onClick={() => navigate('/dashboard')}>{t('error_pages.go_to_panel')}</Button>
      </div>
    </div>
  );
}
