// =============================================================================
// Viewer Context - Unified Command Center State
// =============================================================================
// Provides global state for the unified viewer, enabling coordination between
// map layers, entity selection, timeline, and module panels.

import React, { createContext, useContext, useState, useCallback, ReactNode, useMemo, useEffect, useLayoutEffect, useRef } from 'react';
import { useInRouterContext, useLocation } from 'react-router-dom';
import { logger } from '@/utils/logger';
import { NARROW_SCREEN_QUERY, ONE_PANEL_QUERY, barOrSides, panelToClose, screenMatches, useScreenMatches } from './viewerPanels';
import type { PhotoTag } from '@/utils/fieldPhotos';

// Types for viewer state
export type LayerType =
/* eslint-disable @typescript-eslint/no-explicit-any */
    | 'parcels'
    | 'robots'
    | 'sensors'
    | 'machines'
    | 'livestock'
    | 'weather'
    | 'ndvi'
    | 'crops'
    | 'buildings'
    | 'trees'        // Individual trees (olives, vines, fruit trees)
    | 'waterSources' // Wells, irrigation outlets, springs, ponds
    | 'vegetation'   // Generic vegetation layer type (modules can register via slot system)
    | 'zoning'       // VRA Management Zones layer (used by vegetation module for round-trip navigation)
    | 'fieldPhotos'; // Field photo markers captured during farming operations

// Map interaction modes - mutually exclusive states
export type MapMode =
    | 'VIEW'              // Default: navigation, selection, context menu
    | 'DRAW_PARCEL'       // Drawing new parcel polygon (manual cropping)
    | 'SELECT_CADASTRAL'  // Click on map to query cadastral service
    | 'EDIT_GEOMETRY'     // Editing existing parcel geometry (vertices)
    | 'PICK_LOCATION'     // Picking coordinates on map
    | 'MODULE_PICK'       // A module reads the taps itself; the map selects nothing
    | 'DRAW_GEOMETRY'     // Generic geometry drawing (Point, Polygon, LineString)
    | 'PREVIEW_MODEL'     // Preview single 3D model placement
    | 'STAMP_INSTANCES'   // Brush painting multiple model instances
    | 'ZONING';           // VRA Management Zones (vegetation module)

// 3D Model placement state for preview and stamp modes
export interface ModelPlacementState {
    modelUrl: string;
    scale: number;
    rotation: [number, number, number]; // [heading, pitch, roll] in degrees
    position?: { lat: number; lon: number; height?: number };
}

// Instance data for stamp mode
export interface StampInstance {
    lat: number;
    lon: number;
    height: number;
    scale: number;
    rotation: number; // heading in degrees
    /** 1-based grid row / position (array and line placement of individual plants) */
    row?: number;
    col?: number;
}

// Options for stamp mode
export interface StampOptions {
    density: number;      // 0-1, chance per mouse move
    brushSize: number;    // meters
    randomScale: [number, number]; // [min, max] scale range
    randomRotation: boolean;
}

/** Options for {@link ViewerContextType.selectEntity} */
export interface EntitySelectionOptions {
    /** When true (left asset list only), map runs a camera framing flight */
    cameraFrame?: boolean;
}

export interface ViewerState {
    // Entity selection
    selectedEntityId: string | null;
    selectedEntityType: string | null;
    /** Bumps only when selecting from the left entity list with cameraFrame — Cesium uses this for fly-to */
    entityListCameraNonce: number;

    // Temporal state
    currentDate: Date;
    isTimelinePlaying: boolean;
    photoWindowDays: number | null;
    photoTags: Set<PhotoTag> | null;
    setPhotoTags: (tags: Set<PhotoTag> | null) => void;

    // Layer visibility
    activeLayers: Set<LayerType>;

    // Panel states
    isLeftPanelOpen: boolean;
    isRightPanelOpen: boolean;
    isBottomPanelOpen: boolean;

    // Active module context (NDVI controls, Sensor details, etc.)
    activeContextModule: string | null;

    // Map interaction mode (mutually exclusive states)
    mapMode: MapMode;

    // Entity refresh trigger (increment to signal reload)
    entityRefreshTrigger: number;

    // Parcel focus mode
    focusParcelId: string | null;
    /** Derived — computed as `focusParcelId !== null` */
    isFocusMode: boolean;
}

interface ViewerContextType extends ViewerState {
    // Entity selection
    selectEntity: (id: string | null, type?: string | null, options?: EntitySelectionOptions) => void;
    clearSelection: () => void;

    // Temporal control
    setCurrentDate: (date: Date) => void;
    toggleTimelinePlayback: () => void;
    setPhotoWindowDays: (days: number | null) => void;

    // Layer control
    toggleLayer: (layer: LayerType) => void;
    setLayerActive: (layer: LayerType, active: boolean) => void;
    isLayerActive: (layer: LayerType) => boolean;

    // Panel control
    toggleLeftPanel: () => void;
    toggleRightPanel: () => void;
    toggleBottomPanel: () => void;
    setLeftPanelOpen: (open: boolean) => void;
    setRightPanelOpen: (open: boolean) => void;

    // Context module (what to show in right panel)
    setActiveContextModule: (module: string | null) => void;

    // Map mode control (state machine for interaction modes)
    setMapMode: (mode: MapMode) => void;
    resetMapMode: () => void; // Reset to VIEW mode
    startModulePick: () => void; // Hand the map's taps over to a module

    // Entity refresh (modules call this to signal host to reload entities)
    triggerEntityRefresh: () => void;

    // Focus mode
    setFocusParcel: (id: string | null) => void;
    clearFocusParcel: () => void;

    // Location Picking State
    pickLocation: (callback: (lat: number, lon: number) => void) => void;
    cancelPicking: () => void;
    pickingCallback: ((lat: number, lon: number) => void) | null;

    // Generic Geometry Drawing State
    startDrawing: (type: 'Point' | 'Polygon' | 'LineString' | 'MultiLineString', callback: (geometry: any) => void) => void;
    cancelDrawing: () => void;
    drawingType: 'Point' | 'Polygon' | 'LineString' | 'MultiLineString' | null;
    drawingCallback: ((geometry: any) => void) | null;

    // Cesium viewer access (for map-layer components)
    cesiumViewer: any | null;
    setCesiumViewer: (viewer: any | null) => void;

    // Viewer readiness (CesiumMap pushes, all modules read)
    isViewerReady: boolean;
    setIsViewerReady: (ready: boolean) => void;

    // ==========================================================================
    // 3D Model Placement State (PREVIEW_MODEL and STAMP_INSTANCES modes)
    // ==========================================================================

    // Model preview mode (single model with scale/rotation adjustment)
    modelPlacement: ModelPlacementState | null;
    startModelPreview: (modelUrl: string, position: { lat: number; lon: number }, options?: Partial<ModelPlacementState>) => void;
    updateModelPlacement: (updates: Partial<ModelPlacementState>) => void;
    confirmModelPlacement: () => ModelPlacementState | null;
    cancelModelPlacement: () => void;

    // Stamp mode (brush painting multiple instances)
    stampOptions: StampOptions;
    stampInstances: StampInstance[];
    stampModelUrl: string | null;
    startStampMode: (modelUrl: string, options?: Partial<StampOptions>) => void;
    updateStampOptions: (options: Partial<StampOptions>) => void;
    addStampInstance: (instance: StampInstance) => void;
    setStampInstances: (instances: StampInstance[]) => void;
    confirmStampMode: () => StampInstance[];
    cancelStampMode: () => void;

    // Array mode: set model URL for rendering WITHOUT activating brush handler
    setStampModelOnly: (modelUrl: string | null) => void;
}

const ViewerContext = createContext<ViewerContextType | undefined>(undefined);

// Expose the context itself globally so remote modules can use useContext directly
if (typeof window !== 'undefined') {
    (window as any).__nekazariViewerContextInstance = ViewerContext;
}

interface ViewerProviderProps {
    children: ReactNode;
}

// Default layers to show
const DEFAULT_LAYERS: Set<LayerType> = new Set(['parcels', 'robots', 'sensors']);

/** The link of each arrival: a navigation adds a history entry, a selection made on the page does not. */
const RouteLinkReader: React.FC<{ apply: (search: string) => void }> = ({ apply }) => {
    const location = useLocation();
    useEffect(() => {
        apply(location.search);
        // Once per history entry, not on every render.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [location.key, apply]);
    return null;
};

/** Outside a router there is only the address the page was opened with. */
const MountLinkReader: React.FC<{ apply: (search: string) => void }> = ({ apply }) => {
    useEffect(() => { apply(window.location.search); }, [apply]);
    return null;
};

export const ViewerProvider: React.FC<ViewerProviderProps> = ({ children }) => {
    const inRouter = useInRouterContext();
    // Entity selection
    const [selectedEntityId, setSelectedEntityId] = useState<string | null>(null);
    const [selectedEntityType, setSelectedEntityType] = useState<string | null>(null);
    const selectedIdRef = useRef(selectedEntityId);
    selectedIdRef.current = selectedEntityId;
    const [entityListCameraNonce, setEntityListCameraNonce] = useState(0);

    // Temporal state - default to 90 days ago for satellite data availability
    const [currentDate, setCurrentDateState] = useState<Date>(() => {
        const date = new Date();
        date.setDate(date.getDate() - 90);
        return date;
    });
    const [isTimelinePlaying, setIsTimelinePlaying] = useState(false);
    const [photoWindowDays, setPhotoWindowDays] = useState<number | null>(30);
    const [photoTags, setPhotoTags] = useState<Set<PhotoTag> | null>(null);

    // Layer visibility
    const [activeLayers, setActiveLayers] = useState<Set<LayerType>>(DEFAULT_LAYERS);

    // Panel states
    const [isLeftPanelOpen, setIsLeftPanelOpen] = useState(() => !screenMatches(NARROW_SCREEN_QUERY));
    const [isRightPanelOpen, setIsRightPanelOpen] = useState(false);
    const [isBottomPanelOpen, setIsBottomPanelOpen] = useState(false);

    // Where both panels do not fit, opening one side closes the other. It is
    // decided here because panels are opened from several places (the toggle,
    // a selection, a module).
    const onePanelOnly = useScreenMatches(ONE_PANEL_QUERY);
    // The bar at the bottom follows the same rule against the side panels.
    const panelsBefore = useRef({ left: isLeftPanelOpen, right: isRightPanelOpen, bottom: isBottomPanelOpen });
    useLayoutEffect(() => {
        const now = { left: isLeftPanelOpen, right: isRightPanelOpen, bottom: isBottomPanelOpen };
        const before = panelsBefore.current;
        panelsBefore.current = now;
        if (!onePanelOnly) return;
        const bar = barOrSides(before, now);
        if (bar === 'sides') {
            setIsLeftPanelOpen(false);
            setIsRightPanelOpen(false);
            return;
        }
        if (bar === 'bottom') setIsBottomPanelOpen(false);
        const close = panelToClose(before, now);
        if (close === 'left') setIsLeftPanelOpen(false);
        else if (close === 'right') setIsRightPanelOpen(false);
    }, [onePanelOnly, isLeftPanelOpen, isRightPanelOpen, isBottomPanelOpen]);

    // Active context module
    const [activeContextModule, setActiveContextModuleState] = useState<string | null>(null);

    // Entity refresh trigger
    const [entityRefreshTrigger, setEntityRefreshTrigger] = useState(0);

    // Parcel focus mode
    const [focusParcelId, setFocusParcelId] = useState<string | null>(null);

    // Map interaction mode (state machine)
    const [mapMode, setMapModeState] = useState<MapMode>('VIEW');
    const [pickingCallback, setPickingCallback] = useState<((lat: number, lon: number) => void) | null>(null);

    // Cesium viewer reference (exposed for map-layer components)
    const [cesiumViewer, setCesiumViewerState] = useState<any | null>(null);

    // Viewer readiness (CesiumMap pushes true when ready, all modules read)
    const [isViewerReady, setIsViewerReady] = useState(false);

    // ==========================================================================
    // URL Deep Link Support (Round-trip Navigation from Module Pages)
    // ==========================================================================
    // Applies ?selectedEntity=xxx&activeLayers=vegetation,zoning. Called once per arrival (see
    // RouteLinkReader): this state outlives a page when the next one shares it, so reading the
    // address only when it is mounted loses the link of every navigation without a reload.
    const applyLink = useCallback((search: string) => {
        const searchParams = new URLSearchParams(search);

        const selectedEntity = searchParams.get('selectedEntity');
        if (selectedEntity) {
            logger.log('[ViewerContext] Deep link: selecting entity', selectedEntity);
            // The type of an earlier selection is not this entity's: the viewer names it once loaded.
            if (selectedIdRef.current !== selectedEntity) setSelectedEntityType(null);
            setSelectedEntityId(selectedEntity);
            // Auto-open right panel when entity is selected via URL
            setIsRightPanelOpen(true);
        }

        // activeLayers param (comma-separated list)
        const activeLayersParam = searchParams.get('activeLayers');
        if (activeLayersParam) {
            const layersToActivate = activeLayersParam.split(',').map(l => l.trim()) as LayerType[];
            logger.log('[ViewerContext] Deep link: activating layers', layersToActivate);
            
            // Set the layers from the URL (merge with defaults or replace)
            setActiveLayers(prev => {
                const next = new Set(prev);
                layersToActivate.forEach(layer => {
                    // Validate layer type
                    const validLayers: LayerType[] = ['parcels', 'robots', 'sensors', 'machines', 'livestock',
                        'weather', 'ndvi', 'crops', 'buildings', 'trees', 'waterSources', 'vegetation', 'zoning', 'fieldPhotos'];
                    if (validLayers.includes(layer)) {
                        next.add(layer);
                    }
                });
                return next;
            });
        }

    }, []);

    // Entity selection handlers
    const selectEntity = useCallback((id: string | null, type?: string | null, options?: EntitySelectionOptions) => {
        setSelectedEntityId(id);
        setSelectedEntityType(type ?? null);

        if (options?.cameraFrame && id) {
            setEntityListCameraNonce((n) => n + 1);
        }

        // GLOBAL EVENT DISPATCH - Reliability bridge for remote modules
        window.dispatchEvent(new CustomEvent('nekazari:entity:selected', { 
            detail: { id, type: type ?? null } 
        }));

        // Auto-open right panel when entity selected
        if (id) {
            setIsRightPanelOpen(true);
        }
    }, []);

    const clearSelection = useCallback(() => {
        setSelectedEntityId(null);
        setSelectedEntityType(null);
    }, []);

    // Temporal control handlers
    const setCurrentDate = useCallback((date: Date) => {
        setCurrentDateState(date);
    }, []);

    const toggleTimelinePlayback = useCallback(() => {
        setIsTimelinePlaying(prev => !prev);
    }, []);

    // Layer control handlers
    const toggleLayer = useCallback((layer: LayerType) => {
        setActiveLayers(prev => {
            const next = new Set(prev);
            if (next.has(layer)) {
                next.delete(layer);
            } else {
                next.add(layer);
            }
            return next;
        });
    }, []);

    const setLayerActive = useCallback((layer: LayerType, active: boolean) => {
        setActiveLayers(prev => {
            const next = new Set(prev);
            if (active) {
                next.add(layer);
            } else {
                next.delete(layer);
            }
            return next;
        });
    }, []);

    const isLayerActive = useCallback((layer: LayerType) => {
        return activeLayers.has(layer);
    }, [activeLayers]);

    // Panel control handlers
    const toggleLeftPanel = useCallback(() => {
        setIsLeftPanelOpen(prev => !prev);
    }, []);

    const toggleRightPanel = useCallback(() => {
        setIsRightPanelOpen(prev => !prev);
    }, []);

    const toggleBottomPanel = useCallback(() => {
        setIsBottomPanelOpen(prev => !prev);
    }, []);

    const setLeftPanelOpen = useCallback((open: boolean) => {
        setIsLeftPanelOpen(open);
    }, []);

    const setRightPanelOpen = useCallback((open: boolean) => {
        setIsRightPanelOpen(open);
    }, []);

    // Context module handler
    const setActiveContextModule = useCallback((module: string | null) => {
        setActiveContextModuleState(module);
        if (module) {
            setIsRightPanelOpen(true);
        }
    }, []);

    // Cesium viewer handler
    const setCesiumViewer = useCallback((viewer: any | null) => {
        setCesiumViewerState(viewer);
    }, []);

    // Map mode handlers
    const setMapMode = useCallback((mode: MapMode) => {
        setMapModeState(mode);
        // Auto-open right panel when entering drawing/editing modes
        if (mode !== 'VIEW') {
            setIsRightPanelOpen(true);
        }
    }, []);

    const resetMapMode = useCallback(() => {
        setMapModeState('VIEW');
        setPickingCallback(null); // Clear picking callback when resetting map mode
    }, []);

    const startModulePick = useCallback(() => {
        setMapModeState('MODULE_PICK');
    }, []);

    // Location picking handlers
    const pickLocation = useCallback((callback: (lat: number, lon: number) => void) => {
        setPickingCallback(() => callback); // Store the callback
        setMapModeState('PICK_LOCATION'); // Enter picking mode
    }, []);

    const triggerEntityRefresh = useCallback(() => {
        setEntityRefreshTrigger(prev => prev + 1);
    }, []);

    const setFocusParcel = useCallback((id: string | null) => {
        setFocusParcelId(id);
        if (id) {
            setIsRightPanelOpen(true);
        }
    }, []);

    const clearFocusParcel = useCallback(() => {
        setFocusParcelId(null);
    }, []);

    const cancelPicking = useCallback(() => {
        setPickingCallback(null); // Clear the callback
        setMapModeState('VIEW'); // Return to view mode
    }, []);

    // Generic drawing handlers
    const [drawingType, setDrawingType] = useState<'Point' | 'Polygon' | 'LineString' | 'MultiLineString' | null>(null);
    const [drawingCallback, setDrawingCallback] = useState<((geometry: any) => void) | null>(null);

    const startDrawing = useCallback((type: 'Point' | 'Polygon' | 'LineString' | 'MultiLineString', callback: (geometry: any) => void) => {
        setDrawingType(type);
        setDrawingCallback(() => callback);
        setMapModeState('DRAW_GEOMETRY');
    }, []);

    const cancelDrawing = useCallback(() => {
        setDrawingType(null);
        setDrawingCallback(null);
        setMapModeState('VIEW');
    }, []);

    // ==========================================================================
    // 3D Model Placement State and Handlers
    // ==========================================================================

    // Model preview state (single model)
    const [modelPlacement, setModelPlacement] = useState<ModelPlacementState | null>(null);

    // Stamp mode state (multiple instances)
    const DEFAULT_STAMP_OPTIONS: StampOptions = {
        density: 0.5,
        brushSize: 5,
        randomScale: [0.8, 1.2],
        randomRotation: true,
    };
    const [stampOptions, setStampOptionsState] = useState<StampOptions>(DEFAULT_STAMP_OPTIONS);
    const [stampInstances, setStampInstances] = useState<StampInstance[]>([]);
    const [stampModelUrl, setStampModelUrl] = useState<string | null>(null);

    // Model preview handlers
    const startModelPreview = useCallback((
        modelUrl: string,
        position: { lat: number; lon: number },
        options?: Partial<ModelPlacementState>
    ) => {
        setModelPlacement({
            modelUrl,
            scale: options?.scale ?? 1,
            rotation: options?.rotation ?? [0, 0, 0],
            position,
        });
        setMapModeState('PREVIEW_MODEL');
    }, []);

    const updateModelPlancement = useCallback((updates: Partial<ModelPlacementState>) => {
        setModelPlacement(prev => prev ? { ...prev, ...updates } : null);
    }, []);

    const confirmModelPlacement = useCallback((): ModelPlacementState | null => {
        const result = modelPlacement;
        setModelPlacement(null);
        setMapModeState('VIEW');
        return result;
    }, [modelPlacement]);

    const cancelModelPlacement = useCallback(() => {
        setModelPlacement(null);
        setMapModeState('VIEW');
    }, []);

    // Stamp mode handlers
    const startStampMode = useCallback((modelUrl: string, options?: Partial<StampOptions>) => {
        setStampModelUrl(modelUrl);
        setStampOptionsState(prev => ({ ...prev, ...options }));
        setStampInstances([]);
        setMapModeState('STAMP_INSTANCES');
    }, []);

    const updateStampOptions = useCallback((options: Partial<StampOptions>) => {
        setStampOptionsState(prev => ({ ...prev, ...options }));
    }, []);

    const addStampInstance = useCallback((instance: StampInstance) => {
        setStampInstances(prev => [...prev, instance]);
    }, []);

    const setStampInstancesBatch = useCallback((instances: StampInstance[]) => {
        setStampInstances(instances);
    }, []);

    const confirmStampMode = useCallback((): StampInstance[] => {
        const result = [...stampInstances];
        setStampInstances([]);
        setStampModelUrl(null);
        setMapModeState('VIEW');
        return result;
    }, [stampInstances]);

    const cancelStampMode = useCallback(() => {
        setStampInstances([]);
        setStampModelUrl(null);
        setMapModeState('VIEW');
    }, []);

    // Set stamp model for rendering only (no brush handler activation)
    const setStampModelOnly = useCallback((modelUrl: string | null) => {
        setStampModelUrl(modelUrl);
    }, []);

    const value = useMemo<ViewerContextType>(() => ({
        // State
        selectedEntityId,
        selectedEntityType,
        entityListCameraNonce,
        currentDate,
        isTimelinePlaying,
        photoWindowDays,
        photoTags,
        activeLayers,
        isLeftPanelOpen,
        isRightPanelOpen,
        isBottomPanelOpen,
        activeContextModule,
        mapMode,
        entityRefreshTrigger,
        focusParcelId,
        isFocusMode: focusParcelId !== null,
        pickingCallback, // Expose pickingCallback state
        drawingType,
        drawingCallback,
        cesiumViewer,
        isViewerReady,
        setIsViewerReady,

        // 3D Model Placement State
        modelPlacement,
        stampOptions,
        stampInstances,
        stampModelUrl,

        // Handlers
        selectEntity,
        clearSelection,
        setCurrentDate,
        toggleTimelinePlayback,
        setPhotoWindowDays,
        setPhotoTags,
        toggleLayer,
        setLayerActive,
        isLayerActive,
        toggleLeftPanel,
        toggleRightPanel,
        toggleBottomPanel,
        setLeftPanelOpen,
        setRightPanelOpen,
        setActiveContextModule,
        setMapMode,
        resetMapMode,
        startModulePick,
        triggerEntityRefresh,
        setFocusParcel,
        clearFocusParcel,
        setCesiumViewer,
        pickLocation,
        cancelPicking,
        startDrawing,
        cancelDrawing,

        // 3D Model Placement Handlers
        startModelPreview,
        updateModelPlacement: updateModelPlancement, // Fix typo in function name
        confirmModelPlacement,
        cancelModelPlacement,
        startStampMode,
        updateStampOptions,
        addStampInstance,
        setStampInstances: setStampInstancesBatch,
        confirmStampMode,
        cancelStampMode,
        setStampModelOnly,
    }), [
        selectedEntityId,
        selectedEntityType,
        entityListCameraNonce,
        currentDate,
        isTimelinePlaying,
        photoWindowDays,
        photoTags,
        activeLayers,
        isLeftPanelOpen,
        isRightPanelOpen,
        isBottomPanelOpen,
        activeContextModule,
        mapMode,
        cesiumViewer,
        drawingType,
        modelPlacement,
        stampOptions,
        stampInstances,
        selectEntity,
        clearSelection,
        setCurrentDate,
        toggleTimelinePlayback,
        setPhotoWindowDays,
        setPhotoTags,
        toggleLayer,
        setLayerActive,
        isLayerActive,
        toggleLeftPanel,
        toggleRightPanel,
        toggleBottomPanel,
        setLeftPanelOpen,
        setRightPanelOpen,
        setActiveContextModule,
        setMapMode,
        resetMapMode,
        startModulePick,
        triggerEntityRefresh,
        entityRefreshTrigger,
        focusParcelId,
        setFocusParcel,
        clearFocusParcel,
        setCesiumViewer,
        pickLocation,
        cancelPicking,
        startDrawing,
        cancelDrawing,
        startModelPreview,
        updateModelPlancement,
        confirmModelPlacement,
        cancelModelPlacement,
        startStampMode,
        updateStampOptions,
        addStampInstance,
        setStampInstancesBatch,
        confirmStampMode,
        cancelStampMode,
        setStampModelOnly,
        isViewerReady,
    ]);

    return (
        <ViewerContext.Provider value={value}>
            {inRouter ? <RouteLinkReader apply={applyLink} /> : <MountLinkReader apply={applyLink} />}
            {children}
        </ViewerContext.Provider>
    );
};

export const useViewer = (): ViewerContextType => {
    const context = useContext(ViewerContext);
    if (context === undefined) {
        throw new Error('useViewer must be used within a ViewerProvider');
    }
    return context;
};

// Optional hook for components that may be outside the provider
export const useViewerOptional = (): ViewerContextType | null => {
    return useContext(ViewerContext) ?? null;
};

// NOTE: Do NOT expose hook functions on window.
// Hooks called outside React's render cycle (e.g. in callbacks, effects cleanup, module init)
// cause React error #300 ("Hooks can only be called inside a function component").
// External modules must use window.__nekazariViewerContextInstance with useContext() inside
// their own React component render functions:
//   const ctx = React.useContext(window.__nekazariViewerContextInstance);
// The @nekazari/sdk useViewer() hook wraps this correctly.
