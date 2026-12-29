// =============================================================================
// 500 Server Error Page
// =============================================================================

import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Layout } from '@/components/Layout';
import { AlertTriangle, ArrowLeft, Home, RefreshCw, ChevronDown, ChevronUp } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

/* eslint-disable @typescript-eslint/no-explicit-any */
interface ServerErrorProps {
  error?: Error;
  resetError?: () => void;
}

export const ServerError: React.FC<ServerErrorProps> = ({ error, resetError }) => {
  const navigate = useNavigate();
  const { t } = useI18n();
  const [showDetails, setShowDetails] = useState(false);

  return (
    <Layout hideBreadcrumb>
      <div className="min-h-[60vh] flex items-center justify-center px-4">
        <div className="text-center max-w-2xl">
          {/* Icon */}
          <div className="mb-8 flex justify-center">
            <div className="p-6 bg-nkz-warning-soft rounded-full">
              <AlertTriangle className="w-16 h-16 text-nkz-warning-strong" />
            </div>
          </div>

          {/* Error Message */}
          <h1 className="text-4xl font-bold text-nkz-text-primary mb-4">
            {t('error_pages.server_title')}
          </h1>
          <h2 className="text-2xl font-semibold text-nkz-text-secondary mb-4">
            500 - Internal Server Error
          </h2>
          <p className="text-lg text-nkz-text-secondary mb-2">
            {t('error_pages.server_message')}
          </p>
          <p className="text-sm text-nkz-muted mb-8">
            {t('error_pages.server_retry_later')}
          </p>

          {/* Error Details (if provided) */}
          {error && (
            <div className="mb-8 text-left">
              <Button
                onClick={() => setShowDetails(!showDetails)}
                className="flex items-center justify-between w-full px-4 py-2 bg-nkz-bg-secondary rounded-lg hover:bg-nkz-surface-sunken transition-colors text-sm font-medium text-nkz-text-secondary"
              >
                <span>{t('error_pages.show_details')}</span>
                {showDetails ? (
                  <ChevronUp className="w-4 h-4" />
                ) : (
                  <ChevronDown className="w-4 h-4" />
                )}
              </Button>
              {showDetails && (
                <div className="mt-2 p-4 bg-nkz-bg-secondary rounded-lg text-xs font-mono text-nkz-text-secondary overflow-auto max-h-48">
                  <div className="mb-2">
                    <strong>{t('error_pages.detail_message')}</strong> {error.message}
                  </div>
                  {error.stack && (
                    <div>
                      <strong>Stack:</strong>
                      <pre className="mt-1 whitespace-pre-wrap">{error.stack}</pre>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Actions */}
          <div className="flex flex-col sm:flex-row gap-4 justify-center">
            {resetError && (
              <Button
                onClick={resetError}
                className="inline-flex items-center px-6 py-3 bg-nkz-info text-nkz-text-on-accent rounded-lg hover:bg-nkz-info-strong transition-colors"
              >
                <RefreshCw className="w-5 h-5 mr-2" />
                {t('retry')}
              </Button>
            )}
            <Button
              onClick={() => navigate(-1)}
              className="inline-flex items-center px-6 py-3 bg-nkz-bg-secondary text-nkz-text-secondary rounded-lg hover:bg-nkz-surface-sunken transition-colors"
            >
              <ArrowLeft className="w-5 h-5 mr-2" />
              {t('error_pages.go_back')}
            </Button>
            <Link
              to="/dashboard"
              className="inline-flex items-center px-6 py-3 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition-colors"
            >
              <Home className="w-5 h-5 mr-2" />
              {t('error_pages.go_to_panel')}
            </Link>
          </div>

          {/* Help */}
          <div className="mt-12 pt-8 border-t border-nkz-border">
            <p className="text-sm text-nkz-muted">
              {t('error_pages.if_persists')}{' '}
              <a href={`mailto:${(window as any).__ENV__?.SUPPORT_EMAIL || 'support'}`} className="text-nkz-success-strong hover:text-nkz-success-strong">
                {t('error_pages.support')}
              </a>
            </p>
          </div>
        </div>
      </div>
    </Layout>
  );
};

