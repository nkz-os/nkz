/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 *
 * Viewer Context Hook for Remote Modules
 *
 * This hook provides access to the ViewerContext from remote modules.
 * It uses window.__nekazariViewerContext which is exposed by the host application.
 */

import { useContext } from 'react';
import '../types/global';

// Type definitions for ViewerContext
export interface ViewerContextValue {
  // Entity selection
  selectedEntityId: string | null;
  selectedEntityType: string | null;

  // Temporal state
  currentDate: Date;
  isTimelinePlaying: boolean;

  // Layer visibility
  activeLayers: Set<string>;
  isLayerActive: (layer: string) => boolean;
  setLayerActive: (layer: string, active: boolean) => void;
  toggleLayer: (layer: string) => void;

  // Panel states
  isLeftPanelOpen: boolean;
  isRightPanelOpen: boolean;
  isBottomPanelOpen: boolean;

  // Active module context
  activeContextModule: string | null;

  // Cesium viewer reference
  /**
   * Cesium Viewer instance. @nekazari/sdk intentionally does not depend on
   * `cesium` (kept as a peer-less, lightweight package — see package.json;
   * the host application itself types this as `any` too, see
   * apps/host/src/context/ViewerContext.tsx). Typed `unknown` here so it
   * can't be used accidentally without a cast: consumers that need real
   * Cesium APIs should narrow at their own call site, e.g.
   * `cesiumViewer as import('cesium').Viewer`.
   */
  cesiumViewer: unknown;
  isViewerReady: boolean;   // true when Cesium Viewer construction is complete

  /**
   * What the map is being used for. `'MODULE_PICK'`: a module of the `parcel-outline` slot holds it,
   * and no other click handler should answer. Absent on hosts that do not report it.
   */
  mapMode?: string;

  // Entity selection handlers
  selectEntity: (id: string | null, type?: string | null) => void;
  clearSelection: () => void;

  // Temporal control handlers
  setCurrentDate: (date: Date) => void;
  toggleTimelinePlayback: () => void;

  // Panel control handlers
  toggleLeftPanel: () => void;
  toggleRightPanel: () => void;
  toggleBottomPanel: () => void;
  setLeftPanelOpen: (open: boolean) => void;
  setRightPanelOpen: (open: boolean) => void;
  setActiveContextModule: (module: string | null) => void;
  /** See {@link ViewerContextValue.cesiumViewer} for why this is `unknown`. */
  setCesiumViewer: (viewer: unknown) => void;
}

/**
 * Hook to access the ViewerContext from remote modules.
 * 
 * This hook uses the ViewerContext exposed by the host application.
 * It uses React's useContext directly with the shared context instance.
 * 
 * @throws {Error} If ViewerContext is not available (host app not loaded or not within ViewerProvider)
 * 
 * @example
 * ```tsx
 * import { useViewer } from '@nekazari/sdk';
 * 
 * function MyComponent() {
 *   const { selectedEntityId, toggleLayer } = useViewer();
 *   // ...
 * }
 * ```
 */
export function useViewer(): ViewerContextValue {
  if (typeof window === 'undefined') {
    throw new Error('useViewer can only be used in a browser environment');
  }

  // Get the ViewerContext instance from the host
  const ViewerContext = window.__nekazariViewerContextInstance;
  if (!ViewerContext) {
    throw new Error(
      'ViewerContext is not available. Make sure you are using this hook within the Nekazari platform ' +
      'and that the ViewerProvider is mounted in the host application.'
    );
  }

  const context = useContext(ViewerContext);
  if (context === undefined) {
    throw new Error('useViewer must be used within a ViewerProvider');
  }

  return context as ViewerContextValue;
}

/**
 * Optional hook that returns null if ViewerContext is not available.
 * Useful for components that may be used outside the platform context.
 */
export function useViewerOptional(): ViewerContextValue | null {
  if (typeof window === 'undefined') {
    return null;
  }

  // Get the ViewerContext instance from the host
  const ViewerContext = window.__nekazariViewerContextInstance;
  if (!ViewerContext) {
    return null;
  }

  const context = useContext(ViewerContext);
  return (context ?? null) as ViewerContextValue | null;
}

