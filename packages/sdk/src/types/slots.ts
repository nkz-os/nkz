/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

/**
 * Slot types available in the Nekazari Unified Viewer and Dashboard.
 * These are the extension points where module widgets render.
 */
export type SlotType =
  | 'entity-tree'       // Left panel: entity tree, filters
  | 'map-layer'         // Map overlays, markers, layers
  | 'context-panel'     // Right panel: entity details, controls
  | 'bottom-panel'      // Bottom panel: timeline, charts
  | 'layer-toggle'      // Layer manager toggles
  | 'dashboard-widget'  // Dashboard: module-contributed cards
  | 'admin-tab'         // Admin Control Center: module-contributed tabs
  | 'timeline-track'    // Bottom timeline: one row per module, on the host axis
  | 'parcel-outline';   // New parcel: a module offers its own way to get the outline

/** Definition of a widget rendered in a slot */
export interface SlotWidgetDefinition {
  /** Unique identifier for this widget (e.g. "my-module-layer-toggle") */
  id: string;
  /** Module ID that owns this widget. Used by SlotRenderer for grouping and error isolation. */
  moduleId?: string;
  /** Component name exported by the module (for remote IIFE loading) */
  component: string;
  /** Render priority — lower numbers render first */
  priority: number;
  /** Optional visibility conditions */
  showWhen?: {
    /** Show only when the selected entity matches one of these types */
    entityType?: string[];
    /** Show only when at least one of these layers is active */
    layerActive?: string[];
  };
  /** Default props passed to the widget component */
  defaultProps?: Record<string, unknown>;
  /**
   * For local (bundled) widgets: the actual React component reference.
   * Typed `any` deliberately: a slot widget's real prop shape is unknown to
   * the host/registry (it's whatever the owning module declared), and prop
   * types are contravariant — any narrower placeholder (e.g.
   * `ComponentType<Record<string, unknown>>`) would reject real, specifically
   * typed components on assignment. This is one of the few defensible `any`s.
   */
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  localComponent?: React.ComponentType<any>;
}

/**
 * Complete slot configuration for a module.
 * Each slot type maps to an array of widget definitions.
 * Also supports an optional moduleProvider for React Context sharing.
 */
export interface ModuleViewerSlots {
  'entity-tree'?: SlotWidgetDefinition[];
  'map-layer'?: SlotWidgetDefinition[];
  'context-panel'?: SlotWidgetDefinition[];
  'bottom-panel'?: SlotWidgetDefinition[];
  'layer-toggle'?: SlotWidgetDefinition[];
  'dashboard-widget'?: SlotWidgetDefinition[];
  'admin-tab'?: SlotWidgetDefinition[];
  'timeline-track'?: SlotWidgetDefinition[];
  'parcel-outline'?: SlotWidgetDefinition[];
  /** Optional React Context provider wrapping all widgets from this module together */
  moduleProvider?: React.ComponentType<{ children: React.ReactNode }>;
}

/**
 * Props the host passes to every `timeline-track` widget.
 *
 * A track must render its row with viewer-kit's `TimelineTrackRow` and add no
 * horizontal padding of its own, so it stays aligned with the host axis. It
 * moves the shared cursor through `onCursorChange`.
 */
export interface TimelineTrackProps {
  entityId: string;
  entityType: string | null;
  /** Visible window, UTC-midnight ms. */
  range: { start: number; end: number };
  /** Shared cursor (ViewerContext.currentDate), UTC-midnight ms. */
  cursor: number;
  onCursorChange: (ms: number) => void;
  /** Start of the forecast zone (today), when inside the range. */
  forecastFrom?: number;
}

/**
 * Props the host passes to every `parcel-outline` widget: the outline step of a
 * new parcel, on the main map, while it has no outline yet.
 *
 * The module creates the parcel itself and only reports it: no geometry crosses
 * this contract. While `onPicking(true)` holds, the map belongs to the module and
 * the wizard may be hidden, so the widget draws its confirmation in a portal of its
 * own, at the bottom: the host keeps a bar at the top with a way to cancel. When the
 * person cancels there, the widget is mounted again from the start.
 */
export interface ParcelOutlineSlotProps {
  /**
   * Name already typed by the person, here or in the wizard. Start from it when mounted; while mounted
   * it follows `onNameChange`, so do not copy it back.
   */
  suggestedName?: string;
  /**
   * Every change of the name typed in the widget. The wizard keeps it while it is open: a widget mounted
   * again gets it as `suggestedName`, and drawing by hand starts with it. Missing in older hosts.
   */
  onNameChange?: (name: string) => void;
  /** The parcel exists on the server: the host closes the wizard, reads again and selects it. Call it once. */
  onCreated: (parcel: { id: string; name: string }) => void;
  /** Go to drawing by hand. The host says why, except for `user`. */
  onDrawInstead: (reason: 'user' | 'outside' | 'unavailable') => void;
  /** True while the module needs the map to itself; false when it is done. */
  onPicking: (active: boolean) => void;
  /** Version of this contract. */
  contract: 1;
}
