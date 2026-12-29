// =============================================================================
// 404 Not Found Page
// =============================================================================

import React from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Layout } from '@/components/Layout';
import { Home, ArrowLeft } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

export const NotFound: React.FC = () => {
  const navigate = useNavigate();
  const { t } = useI18n();

  return (
    <Layout hideBreadcrumb>
      <div className="min-h-[60vh] flex items-center justify-center px-4">
        <div className="text-center max-w-2xl">
          {/* Large 404 Number */}
          <div className="mb-8">
            <h1 className="text-9xl font-extrabold text-transparent bg-clip-text bg-gradient-to-r from-green-500 to-green-700">
              404
            </h1>
          </div>

          {/* Error Message */}
          <h2 className="text-3xl font-bold text-nkz-text-primary mb-4">
            {t('error_pages.not_found_title')}
          </h2>
          <p className="text-lg text-nkz-text-secondary mb-8">
            {t('error_pages.not_found_message')}
          </p>

          {/* Actions */}
          <div className="flex flex-col sm:flex-row gap-4 justify-center">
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

          {/* Quick Links */}
          <div className="mt-12 pt-8 border-t border-nkz-border">
            <p className="text-sm text-nkz-muted mb-4">{t('error_pages.useful_links')}</p>
            <div className="flex flex-wrap gap-4 justify-center">
              <Link to="/dashboard" className="text-nkz-success-strong hover:text-nkz-success-strong text-sm">
                {t('dashboard.title')}
              </Link>
              <Link to="/entities" className="text-nkz-success-strong hover:text-nkz-success-strong text-sm">
                {t('navigation.entities')}
              </Link>
              <Link to="/risks" className="text-nkz-success-strong hover:text-nkz-success-strong text-sm">
                {t('navigation.alerts')}
              </Link>
              <Link to="/settings" className="text-nkz-success-strong hover:text-nkz-success-strong text-sm">
                {t('navigation.settings')}
              </Link>
            </div>
          </div>
        </div>
      </div>
    </Layout>
  );
};

