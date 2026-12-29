import React from 'react';
import * as ReactDOMClient from 'react-dom/client';
import App from './App.tsx';
import './index.css';

// Expose React globally for SDK hooks (useViewer) that access window.React.
// Required for backward compatibility with @nekazari/sdk pre-MF-native hooks.
/* eslint-disable @typescript-eslint/no-explicit-any */
(window as any).React = React;
// Cesium CSS is imported by Cesium-using components (CesiumMap, MobileViewer) via lazy chunks
import { ErrorBoundary } from './components/ErrorBoundary';
import { initHostI18n } from './i18n/init';
import { logger } from '@/utils/logger';
import { isOwnChunkFailure, reloadOnceForStaleChunk } from '@/utils/staleChunk';


// =============================================================================
// Global Error Handlers
// =============================================================================

window.onerror = (message, source, lineno, colno, error) => {
  // Benign browser quirk when layout reads run inside ResizeObserver (uPlot, charts, flex).
  if (typeof message === 'string' && message.includes('ResizeObserver loop')) {
    return true;
  }
  logger.error('[NKZ] Uncaught error:', message, { source, lineno, colno, error });
  return false;
};
window.onunhandledrejection = (event) => {
  logger.error('[NKZ] Unhandled rejection:', event.reason);
};

// A page of the host whose file is gone (a release while the tab was open) or did not arrive:
// reload once. If it already reloaded, the error goes on to the boundary, which shows the notice.
window.addEventListener('vite:preloadError', (event) => {
  const failure = (event as Event & { payload?: unknown }).payload;
  if (isOwnChunkFailure(failure) && reloadOnceForStaleChunk()) event.preventDefault();
});

// =============================================================================
// Application Bootstrap
// =============================================================================

const rootElement = document.getElementById('root');
if (!rootElement) {
  throw new Error('Root element #root not found');
}

const root = ReactDOMClient.createRoot(rootElement);

// Initialize i18n BEFORE rendering so modules that call addResourceBundle()
// at import time operate on an already-initialized i18next instance.
// initHostI18n is idempotent (skips if already initialized).
initHostI18n().finally(() => {
  root.render(
    <React.StrictMode>
      <ErrorBoundary componentName="Application">
        <App />
      </ErrorBoundary>
    </React.StrictMode>
  );
});
