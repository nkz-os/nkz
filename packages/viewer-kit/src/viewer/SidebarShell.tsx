/**
 * SidebarShell — compound component for left/right sidebar rails.
 *
 * State machine: closed → compact → expanded → closed (click cycle).
 * With `expandable={false}` the cycle is closed → compact → closed.
 * The panel never grows wider than the screen minus `screenMargin`, so
 * its toggle stays on screen and some map stays visible.
 * Supports drag-resize on the inner edge.
 *
 * Sub-components:
 *   SidebarShell.Pinned   — top pinned content (always visible)
 *   SidebarShell.Groups   — scrollable module groups (flex-1)
 *   SidebarShell.Hidden   — bottom hidden-modules drawer
 */
import React, { useState, useCallback, useEffect, useRef } from 'react';
import clsx from 'clsx';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type SidebarState = 'closed' | 'compact' | 'expanded';

export type SidebarVariant = 'glass' | 'solid';

export interface SidebarLabels {
  /** Tooltip for the toggle button when sidebar is closed */
  openLabel?: string;
  /** Tooltip for the toggle button when sidebar is open (compact) */
  expandLabel?: string;
  /** Tooltip for the toggle button when sidebar is open (expanded) */
  closeLabel?: string;
  /** Tooltip in the popover when sidebar is closed */
  openTooltip?: string;
  /** Tooltip in the popover when sidebar is compact */
  expandTooltip?: string;
  /** Tooltip in the popover when sidebar is expanded */
  closeTooltip?: string;
}

interface SidebarShellRootProps {
  side: 'left' | 'right';
  state: SidebarState;
  onStateChange: (state: SidebarState) => void;
  variant?: SidebarVariant;
  compactWidth?: number;
  expandedWidth?: number;
  minWidth?: number;
  maxWidth?: number;
  /** Screen width (px) the open panel always leaves free. Holds the toggle and a strip of map. */
  screenMargin?: number;
  /** When false there is no expanded step: the toggle of an open panel closes it. */
  expandable?: boolean;
  children: React.ReactNode;
  className?: string;
  /**
   * Localised labels for the toggle button. viewer-kit has no i18n runtime
   * of its own (it's a framework-agnostic-to-language shared package used by
   * ~20 modules) — consumers own translation and inject strings here. The
   * defaults below are a plain-English fallback for callers that don't pass
   * `labels`, not a substitute for passing translated ones.
   */
  labels?: SidebarLabels;
}

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const STATE_CYCLE: SidebarState[] = ['closed', 'compact', 'expanded', 'closed'];

/** Next state on a toggle click. */
export function nextSidebarState(state: SidebarState, expandable: boolean): SidebarState {
  if (!expandable) return state === 'closed' ? 'compact' : 'closed';
  return STATE_CYCLE[(STATE_CYCLE.indexOf(state) + 1) % STATE_CYCLE.length];
}

/** CSS width of an open panel: the wanted width, never more than the screen minus the margin. */
export function shownSidebarWidth(width: number, screenMargin: number): string {
  return `min(${width}px, calc(100vw - ${screenMargin}px))`;
}

// ---------------------------------------------------------------------------
// Root
// ---------------------------------------------------------------------------

function SidebarShellRoot({
  side,
  state,
  onStateChange,
  variant = 'solid',
  compactWidth = 380,
  expandedWidth = 650,
  minWidth = 320,
  maxWidth = 720,
  screenMargin = 72,
  expandable = true,
  children,
  className,
  labels: labelsProp,
}: SidebarShellRootProps) {
  const labels: Required<SidebarLabels> = {
    openLabel: 'Open panel',
    expandLabel: 'Expand panel',
    closeLabel: 'Close panel',
    openTooltip: 'Open panel',
    expandTooltip: 'Expand',
    closeTooltip: 'Close panel',
    ...labelsProp,
  };
  const isOpen = state !== 'closed';
  // The toggle of an open panel either expands it or closes it.
  const togglesToExpand = state === 'compact' && expandable;
  const closesWithoutExpanding = state === 'compact' && !expandable;
  const [width, setWidth] = useState(
    state === 'expanded' ? expandedWidth : compactWidth,
  );
  const resizingRef = useRef(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);

  // The content is removed when the panel closes. If the keyboard focus was in
  // it (the panel was closed from outside, not with its toggle), it goes to the
  // toggle instead of being lost.
  const focusInside = useRef(false);
  const wasOpen = useRef(isOpen);
  useEffect(() => {
    const closedNow = wasOpen.current && !isOpen;
    wasOpen.current = isOpen;
    if (!closedNow || !focusInside.current) return;
    focusInside.current = false;
    const active = document.activeElement;
    if (!active || active === document.body) toggleRef.current?.focus();
  }, [isOpen]);

  // Sync width when state changes
  useEffect(() => {
    setWidth(state === 'expanded' ? expandedWidth : compactWidth);
  }, [state, compactWidth, expandedWidth]);

  const handleCycle = useCallback(() => {
    onStateChange(nextSidebarState(state, expandable));
  }, [state, expandable, onStateChange]);

  // --------------- Drag resize ---------------

  const handleResizeStart = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      resizingRef.current = true;

      const startX = e.clientX;
      // Start from the width on screen: the wanted width may be larger than the screen allows.
      const startWidth = rootRef.current?.getBoundingClientRect().width || width;

      const handleMouseMove = (me: MouseEvent) => {
        if (!resizingRef.current) return;
        const delta =
          side === 'right' ? startX - me.clientX : me.clientX - startX;
        const newWidth = Math.min(
          maxWidth,
          Math.max(minWidth, startWidth + delta),
        );
        setWidth(newWidth);

        // Auto-promote to expanded when dragged past compact threshold
        if (newWidth > compactWidth + 40 && state === 'compact') {
          onStateChange('expanded');
        }
      };

      const handleMouseUp = () => {
        resizingRef.current = false;
        document.removeEventListener('mousemove', handleMouseMove);
        document.removeEventListener('mouseup', handleMouseUp);
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
      };

      document.addEventListener('mousemove', handleMouseMove);
      document.addEventListener('mouseup', handleMouseUp);
      document.body.style.cursor = 'ew-resize';
      document.body.style.userSelect = 'none';
    },
    [side, width, minWidth, maxWidth, compactWidth, state, onStateChange],
  );

  const surfaceClass = variant === 'glass'
    ? 'bg-nkz-surface/30 backdrop-blur-md'
    : 'bg-nkz-surface';

  // --------------- Render ---------------

  return (
    <div
      ref={rootRef}
      className={clsx(
        'relative h-full z-nkz-rail pointer-events-auto',
        isOpen ? 'overflow-visible' : 'border-0 shadow-none bg-transparent',
      )}
      style={{
        width: isOpen ? shownSidebarWidth(width, screenMargin) : 'auto',
        minWidth: isOpen ? shownSidebarWidth(width, screenMargin) : undefined,
      }}
    >
      {/* Toggle button — anchored with fixed offset to avoid clipping */}
      <button
        ref={toggleRef}
        onClick={handleCycle}
        aria-expanded={isOpen}
        className={clsx(
          'absolute top-1/2 -translate-y-1/2 z-50 group',
          'p-2 rounded-full',
          'bg-nkz-surface border border-nkz-border shadow-xl',
          'text-nkz-text-secondary hover:text-nkz-accent-base hover:bg-nkz-surface-sunken hover:scale-110',
          'active:scale-95 transition-all duration-300',
          'flex items-center justify-center',
          isOpen
            ? (side === 'left' ? '-right-4' : '-left-4')
            : (side === 'left' ? 'left-2' : 'right-2'),
        )}
        title={
          isOpen
            ? (togglesToExpand ? labels.expandLabel : labels.closeLabel)
            : labels.openLabel
        }
        aria-label={
          isOpen
            ? (togglesToExpand ? labels.expandLabel : labels.closeLabel)
            : labels.openLabel
        }
      >
        <svg
          width="20"
          height="20"
          viewBox="0 0 20 20"
          fill="none"
          aria-hidden="true"
          className={
            !isOpen
              ? (side === 'left' ? '' : 'rotate-180')
              : closesWithoutExpanding
                ? 'rotate-180'
              : state === 'compact'
                ? (side === 'left' ? 'rotate-0' : 'rotate-180')
                : (side === 'left' ? 'rotate-180' : 'rotate-0')
          }
        >
          <path
            d={isOpen && state === 'expanded'
              ? (side === 'left' ? 'M12 6l-4 4 4 4' : 'M8 6l4 4-4 4')
              : (side === 'left' ? 'M8 6l4 4-4 4' : 'M12 6l-4 4 4 4')
            }
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <span className={clsx(
          'absolute top-1/2 -translate-y-1/2 px-2 py-1 bg-nkz-surface-inverse text-nkz-text-on-inverse text-xs rounded',
          'opacity-0 group-hover:opacity-100 transition-opacity whitespace-nowrap pointer-events-none',
          side === 'left' ? 'left-full ml-2' : 'right-full mr-2',
        )}>
          {!isOpen
            ? labels.openTooltip
            : togglesToExpand
              ? labels.expandTooltip
              : labels.closeTooltip
          }
        </span>
      </button>

      {/* Content container with overflow hidden — only rendered when open */}
      {isOpen && (
        <div
          onFocus={() => { focusInside.current = true; }}
          onBlur={(e) => {
            // Leaving for another element clears it; a blur to nowhere (the content was removed) does not.
            if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget as Node)) focusInside.current = false;
          }}
          className={clsx(
            'flex flex-col h-full',
            surfaceClass,
            'text-nkz-text-primary',
            'border border-nkz-border',
            side === 'left' ? 'border-r ml-4' : 'border-l mr-4',
            'shadow-nkz-lg rounded-xl',
            'transition-all duration-nkz-normal overflow-y-auto',
            className,
          )}
        >
          <div className="flex flex-col flex-1 min-h-0">{children}</div>

          {/* Resize handle */}
          <div
            onMouseDown={handleResizeStart}
            className={clsx(
              'absolute top-0 bottom-0 w-1 cursor-ew-resize z-20 group',
              side === 'left' ? '-right-0.5' : '-left-0.5',
            )}
          >
            <div className="w-full h-full opacity-0 group-hover:opacity-100 transition-opacity bg-nkz-accent-base rounded-full" />
          </div>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Sub-components
// ---------------------------------------------------------------------------

function SidebarShellPinned({ children }: { children: React.ReactNode }) {
  return (
    <div className="border-b border-nkz-border flex-shrink-0">{children}</div>
  );
}

function SidebarShellGroups({ children }: { children: React.ReactNode }) {
  return <div className="flex-1 overflow-y-auto">{children}</div>;
}

function SidebarShellHidden({ children }: { children: React.ReactNode }) {
  return (
    <div className="border-t border-nkz-border flex-shrink-0">{children}</div>
  );
}

// ---------------------------------------------------------------------------
// Export
// ---------------------------------------------------------------------------

export const SidebarShell = Object.assign(SidebarShellRoot, {
  Pinned: SidebarShellPinned,
  Groups: SidebarShellGroups,
  Hidden: SidebarShellHidden,
});
