// =============================================================================
// Terms Acceptance Component - Multi-language Terms and Conditions
// =============================================================================

import React, { useState, useEffect } from 'react';
import { useI18n } from '@/context/I18nContext';
import api from '@/services/api';
import { FileText, Loader2, AlertCircle, ChevronDown, ChevronUp } from 'lucide-react';
import { sanitizeTermsHtml } from '@/utils/sanitize';
import { logger } from '@/utils/logger';
import { Button, Input } from '@nekazari/ui-kit';
import { DATE, formatDate as writeDate } from '@/utils/dateLocale';


interface TermsAcceptanceProps {
  onAcceptChange: (accepted: boolean) => void;
  required?: boolean;
}

interface TermsContent {
  content: string;
  last_updated: string;
  language: string;
}

export const TermsAcceptance: React.FC<TermsAcceptanceProps> = ({
  onAcceptChange,
  required = true
}) => {
  const { t, language } = useI18n();
  const [accepted, setAccepted] = useState(false);
  const [termsContent, setTermsContent] = useState<TermsContent | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showTerms, setShowTerms] = useState(false);

  useEffect(() => {
    loadTerms();
  }, [language]);

  const loadTerms = async () => {
    try {
      setLoading(true);
      setError(null);
      const data = await api.getTerms(language);
      if (data && data.content) {
        setTermsContent(data);
      } else {
        setError(t('terms.no_terms'));
      }
    } catch (err: any) {
      logger.error('Error loading terms:', err);
      if (err.response?.status === 404) {
        setError(t('terms.no_terms'));
      } else {
        setError(t('terms.error'));
      }
    } finally {
      setLoading(false);
    }
  };

  const handleAcceptChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const newAccepted = e.target.checked;
    setAccepted(newAccepted);
    onAcceptChange(newAccepted);
  };

  const formatDate = (dateString: string) => {
    try {
      return writeDate(dateString, language, DATE);
    } catch {
      return dateString;
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex items-start gap-3">
        <Input
          type="checkbox"
          id="terms-acceptance"
          checked={accepted}
          onChange={handleAcceptChange}
          className="mt-1 w-4 h-4 text-nkz-success border-nkz-border rounded focus:ring-green-500"
          required={required}
        />
        <div className="flex-1">
          <label htmlFor="terms-acceptance" className="text-sm text-nkz-text-secondary cursor-pointer">
            {t('terms.accept')}
          </label>
          {termsContent && (
            <p className="text-xs text-nkz-muted mt-1">
              {t('terms.last_updated', { date: formatDate(termsContent.last_updated) })}
            </p>
          )}
        </div>
      </div>

      {termsContent && (
        <div className="border border-nkz-border rounded-lg overflow-hidden">
          <Button
            type="button"
            onClick={() => setShowTerms(!showTerms)}
            className="w-full px-4 py-2 bg-nkz-bg-secondary hover:bg-nkz-surface-sunken transition-colors flex items-center justify-between text-sm font-medium text-nkz-text-secondary"
          >
            <div className="flex items-center gap-2">
              <FileText className="w-4 h-4" />
              <span>{t('terms.view_terms')}</span>
            </div>
            {showTerms ? (
              <ChevronUp className="w-4 h-4" />
            ) : (
              <ChevronDown className="w-4 h-4" />
            )}
          </Button>
          {showTerms && (
            <div className="p-4 bg-nkz-surface max-h-64 overflow-y-auto">
              <div
                className="text-sm text-nkz-text-secondary prose prose-sm max-w-none"
                dangerouslySetInnerHTML={{ __html: sanitizeTermsHtml(termsContent.content) }}
              />
            </div>
          )}
        </div>
      )}

      {loading && (
        <div className="flex items-center gap-2 text-sm text-nkz-muted">
          <Loader2 className="w-4 h-4 animate-spin" />
          <span>{t('terms.loading')}</span>
        </div>
      )}

      {error && !loading && (
        <div className="flex items-center gap-2 text-sm text-amber-600 bg-amber-50 border border-amber-200 rounded-lg p-3">
          <AlertCircle className="w-4 h-4 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}
    </div>
  );
};

