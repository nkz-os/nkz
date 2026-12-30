import React from 'react';
import i18n from 'i18next';
import { RefreshCw } from 'lucide-react';

// The texts may not have loaded when the start itself fails: each one carries its own fallback.
const text = (key: string, fallback: string): string => {
  const path = `error_pages.${key}`;
  return i18n.isInitialized && i18n.exists(path, { ns: 'common' }) ? String(i18n.t(path, { ns: 'common' })) : fallback;
};

/**
 * Shown when the application could not start. Needs no router, session or provider.
 * It tells the person what to do; the error itself goes to the log, and only its
 * short message is offered, folded, for whoever has to report it.
 */
export const StartupFailureNotice: React.FC<{ error?: Error | null }> = ({ error }) => (
  <div role="alert" className="min-h-screen flex items-center justify-center px-4 bg-nkz-canvas">
    <div className="text-center max-w-md">
      <h1 className="text-2xl font-bold text-nkz-text-primary mb-3">
        {text('startup_title', 'The platform could not start')}
      </h1>
      <p className="text-nkz-text-secondary mb-6">
        {text('startup_message', 'Something failed while opening the platform. Reload the page; if it stays the same, try again in a few minutes.')}
      </p>
      <button
        type="button"
        onClick={() => window.location.reload()}
        className="inline-flex items-center px-6 py-3 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition-colors"
      >
        <RefreshCw className="w-5 h-5 mr-2" />
        {text('page_load_reload', 'Reload the page')}
      </button>
      {error?.message && (
        <details className="mt-6 text-left text-sm text-nkz-text-secondary">
          <summary className="cursor-pointer">{text('startup_detail', 'Technical detail')}</summary>
          <p className="mt-2 break-words">{error.message}</p>
        </details>
      )}
    </div>
  </div>
);
