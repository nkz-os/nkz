import React from 'react';
import i18n from 'i18next';
import { RefreshCw } from 'lucide-react';

const text = (key: string): string => String(i18n.t(`error_pages.${key}`, { ns: 'common' }));

/** Shown when a page of the host could not be loaded even after one reload. Needs no router, session or provider. */
export const StaleVersionNotice: React.FC = () => (
  <div role="alert" className="min-h-screen flex items-center justify-center px-4 bg-nkz-canvas">
    <div className="text-center max-w-md">
      <h1 className="text-2xl font-bold text-nkz-text-primary mb-3">{text('page_load_title')}</h1>
      <p className="text-nkz-text-secondary mb-6">{text('page_load_message')}</p>
      <button
        type="button"
        onClick={() => window.location.reload()}
        className="inline-flex items-center px-6 py-3 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition-colors"
      >
        <RefreshCw className="w-5 h-5 mr-2" />
        {text('page_load_reload')}
      </button>
    </div>
  </div>
);
