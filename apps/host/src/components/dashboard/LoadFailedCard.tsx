import React from 'react';
import { AlertCircle } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

interface LoadFailedCardProps {
  title: string;
  onRetry: () => void;
}

/** Stands in for a dashboard card whose request failed or timed out. */
export const LoadFailedCard: React.FC<LoadFailedCardProps> = ({ title, onRetry }) => {
  const { t } = useI18n();
  return (
    <div role="alert" className="bg-nkz-surface rounded-2xl shadow-lg overflow-hidden">
      <div className="px-6 py-4 border-b border-nkz-border">
        <h2 className="text-xl font-bold text-nkz-text-primary">{title}</h2>
      </div>
      <div className="p-6 text-center py-12">
        <AlertCircle className="w-16 h-16 text-nkz-danger mx-auto mb-4" />
        <p className="text-nkz-text-secondary mb-4">{t('dashboard.load_failed')}</p>
        <Button variant="secondary" onClick={onRetry}>{t('retry')}</Button>
      </div>
    </div>
  );
};

/** Under a card that still shows its last good answer after a failed refresh. */
export const RefreshFailedNote: React.FC<{ onRetry: () => void }> = ({ onRetry }) => {
  const { t } = useI18n();
  return (
    <div role="status" className="mt-2 flex items-center justify-end gap-2 text-xs text-nkz-text-secondary">
      <AlertCircle className="w-4 h-4 text-nkz-warning flex-shrink-0" />
      <span>{t('dashboard.refresh_failed')}</span>
      <Button variant="ghost" size="sm" onClick={onRetry}>{t('retry')}</Button>
    </div>
  );
};
