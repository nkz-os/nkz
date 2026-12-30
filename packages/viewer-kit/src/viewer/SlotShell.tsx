/**
 * SlotShell — wrapper for viewer slot widgets with optional error boundary
 * and accent scope.
 *
 * SlotShell:      Full wrapper with Header (title + icon + collapse chevron)
 *                 and Body, inside a glass Panel.
 * SlotShellCompact: Minimal wrapper, no header — just Panel + Body.
 */
import React, { Component } from 'react';
import clsx from 'clsx';
import { AccentScope, type Accent } from '@nekazari/design-tokens';
import { Panel, IconButton } from '@nekazari/ui-kit';
import { SlotChromeContext } from './SlotChrome';

// ---------------------------------------------------------------------------
// ModuleErrorBoundary — class component required for React error boundaries
// ---------------------------------------------------------------------------

interface ModuleErrorBoundaryProps {
  moduleId: string;
  children: React.ReactNode;
}

interface ModuleErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

class ModuleErrorBoundary extends Component<
  ModuleErrorBoundaryProps,
  ModuleErrorBoundaryState
> {
  constructor(props: ModuleErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(
    error: Error,
  ): ModuleErrorBoundaryState {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error(
      `[SlotShell] Module "${this.props.moduleId}" crashed:`,
      error,
      info,
    );
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="p-nkz-stack bg-nkz-danger-soft border border-nkz-danger-strong rounded-nkz-md">
          <p className="text-nkz-sm text-nkz-danger-strong font-medium">
            Error en modulo: {this.props.moduleId}
          </p>
          <p className="text-nkz-xs text-nkz-danger-strong mt-nkz-tight">
            {this.state.error?.message ?? 'Unknown error'}
          </p>
        </div>
      );
    }
    return this.props.children;
  }
}

// ---------------------------------------------------------------------------
// SlotShell
// ---------------------------------------------------------------------------

export interface SlotShellProps {
  moduleId: string;
  accent?: Accent;
  title?: string;
  icon?: React.ReactNode;
  collapsible?: boolean;
  defaultCollapsed?: boolean;
  children: React.ReactNode;
  className?: string;
}

function SlotShell({
  moduleId,
  accent,
  title,
  icon,
  collapsible = false,
  defaultCollapsed = false,
  children,
  className,
}: SlotShellProps) {
  const [collapsed, setCollapsed] = React.useState(defaultCollapsed);
  const hasHeader = Boolean(title || icon || collapsible);

  // The host may offer "hide this module". A frame with a header claims the
  // offer before the first paint, so the host never paints its own header
  // above this one; the first claim of the module carries the control.
  const chrome = React.useContext(SlotChromeContext);
  const [showEye, setShowEye] = React.useState(false);
  React.useLayoutEffect(() => {
    if (!chrome || !hasHeader) return undefined;
    const claimed = chrome.claim();
    setShowEye(claimed.showEye);
    return () => {
      claimed.release();
      setShowEye(false);
    };
  }, [chrome, hasHeader]);

  const collapseButton = (
            <IconButton
              aria-label={collapsed ? 'Expand' : 'Collapse'}
              onClick={() => setCollapsed((c) => !c)}
              size="sm"
            >
              <svg
                width="12"
                height="12"
                viewBox="0 0 12 12"
                fill="none"
                className={clsx(
                  'transition-transform duration-nkz-fast',
                  collapsed && '-rotate-90',
                )}
                aria-hidden="true"
              >
                <path
                  d="M3 5l3 3 3-3"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </IconButton>
  );

  const content = (
    <Panel variant="solid" className={clsx('rounded-xl shadow-nkz-md bg-nkz-surface border border-nkz-border', className)}>
      {hasHeader && (
        <Panel.Header>
          <Panel.Title icon={icon}>{title}</Panel.Title>
          {chrome && showEye ? (
            <div className="flex items-center gap-nkz-tight">
            <IconButton aria-label={chrome.hideLabel} onClick={chrome.onHide} size="sm">
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z" />
                <circle cx="12" cy="12" r="3" />
              </svg>
            </IconButton>
              {collapsible && collapseButton}
            </div>
          ) : (
            collapsible && collapseButton
          )}
        </Panel.Header>
      )}
      {!collapsed && <Panel.Body>{children}</Panel.Body>}
    </Panel>
  );

  return (
    <ModuleErrorBoundary moduleId={moduleId}>
      {accent ? (
        <AccentScope accent={accent}>{content}</AccentScope>
      ) : (
        content
      )}
    </ModuleErrorBoundary>
  );
}

// ---------------------------------------------------------------------------
// SlotShellCompact
// ---------------------------------------------------------------------------

export interface SlotShellCompactProps {
  moduleId: string;
  accent?: Accent;
  children: React.ReactNode;
  className?: string;
}

function SlotShellCompact({
  moduleId,
  accent,
  children,
  className,
}: SlotShellCompactProps) {
  const content = (
    <Panel variant="solid" className={clsx('rounded-xl shadow-nkz-md bg-nkz-surface border border-nkz-border', className)}>
      <Panel.Body>{children}</Panel.Body>
    </Panel>
  );

  return (
    <ModuleErrorBoundary moduleId={moduleId}>
      {accent ? (
        <AccentScope accent={accent}>{content}</AccentScope>
      ) : (
        content
      )}
    </ModuleErrorBoundary>
  );
}

export { SlotShell, SlotShellCompact };
