// =============================================================================
// Unified Viewer - Command Center Layout
// =============================================================================
// Full-screen viewer with persistent CesiumMap and collapsible overlay panels.
// Uses the Slot System to render widgets from modules dynamically.

import React, { useState, useEffect, useCallback, useMemo, useRef, Suspense } from 'react';
import { useSensorMarks } from '@/hooks/useSensorMarks';
import { CesiumMap } from '@/components/CesiumMap';
import { EntityWizard } from '@/components/EntityWizard';
import { PlacementToolbar } from '@/components/EntityWizard/PlacementToolbar';
import { ViewerHeader } from '@/components/viewer/ViewerHeader';
import { ViewerModulesSection } from '@/components/viewer/ViewerModulesSection';
import { HiddenModulesRow } from '@/components/viewer/HiddenModulesRow';
import { SlotRenderer } from '@/components/SlotRenderer';
import { MapToolbar } from '@/components/viewer/MapToolbar';
import { ModulePickBar } from '@/components/viewer/ModulePickBar';
import { MapDrawingOverlay } from '@/components/viewer/MapDrawingOverlay';
import { ParcelForm } from '@/components/parcels/ParcelForm';
import { useViewer } from '@/context/ViewerContext';
import { DEVICE_CREATOR_ROLES, ENTITY_CREATOR_ROLES, wizardStartFor } from '@/components/EntityWizard/parcelEntry';
import { useNewParcelRequest } from '@/components/EntityWizard/useNewParcelRequest';
import { NARROW_SCREEN_QUERY, ONE_PANEL_QUERY, bottomBarInsets, useScreenMatches } from '@/context/viewerPanels';
import { SlotRegistryProvider } from '@/context/SlotRegistry';
import { useAuth } from '@/context/KeycloakAuthContext';
import { useModules } from '@/context/ModuleContext';
import { useI18n } from '@/context/I18nContext';
import api from '@/services/api';
import { parcelApi } from '@/services/parcelApi';
import { cadastralApi } from '@/services/cadastralApi';
import { parseFieldPhotos, photosInWindow, photosByTag, FieldPhotoRecord } from '@/utils/fieldPhotos';
import { FieldPhotoCarousel } from '@/components/viewer/FieldPhotoCarousel';
import { CoreTimelineControls } from '@/components/viewer/CoreTimelineControls';
import { ViewerTimeline } from './viewer/ViewerTimeline';
import { useDeepLinkSelection } from '@/hooks/useDeepLinkSelection';
import { useViewerTimelineRange } from '@/hooks/useViewerTimelineRange';
import { calculatePolygonAreaHectares } from '@/utils/geo';
import { isRelatedToParcel } from '@/utils/entityRelations';
import { logger } from '@/utils/logger';
import { failureMessage } from '@/utils/requestFailure';
import { useViewerProfile } from '@/context/ThemeContext';
import { ThemeProvider } from '@nekazari/design-tokens';
import { SidebarShell } from '@nekazari/viewer-kit';
type SidebarState = 'closed' | 'compact' | 'expanded';
import '@nekazari/design-tokens/css';
import type { Robot, Sensor, Parcel, AgriculturalMachine, LivestockAnimal, WeatherStation, GeoPolygon } from '@/types';
import { useNotification } from '@/hooks/useNotification';
import { useToastContext } from '@/context/ToastContext';
import { Button } from '@nekazari/ui-kit';
import {

    ChevronDown,
    ChevronUp,
    Loader2,
} from 'lucide-react';
import { ParcelFocusButton } from '@/components/viewer/ParcelFocusButton';
import { useEntitiesChanged } from '@/hooks/useEntitiesChanged';
import { AssetListMemoryProvider } from '@/hooks/AssetListMemoryProvider';

// Opaque surface styles for viewer overlays
const overlayPanel = {
    base: 'bg-nkz-surface border border-nkz-border shadow-xl',
    header: 'bg-nkz-surface-sunken',
};

// Loading fallback for lazy-loaded content
const PanelLoadingFallback: React.FC = () => (
    <div className="flex items-center justify-center h-full">
        <Loader2 className="w-6 h-6 animate-spin text-nkz-text-muted" />
    </div>
);

/** Inner viewer component that uses SlotRegistry */
const UnifiedViewerInner: React.FC = () => {
    const { hasAnyRole } = useAuth();
    const { modules } = useModules();
    const { t } = useI18n();
    const { showNotification } = useNotification();
    const toast = useToastContext();

    // Combined state logic for sidebar
    const {
        isLayerActive,
        isLeftPanelOpen,
        isRightPanelOpen,
        isBottomPanelOpen,
        toggleLeftPanel,
        toggleRightPanel,
        toggleBottomPanel,
        currentDate,
        selectedEntityId,
        selectedEntityType: _selectedEntityType,
        mapMode,
        setMapMode,
        cancelDrawing,
        resetMapMode,
        pickingCallback,
        cancelPicking,
        drawingType,
        drawingCallback,
        selectEntity,
        photoWindowDays,
        photoTags,
        focusParcelId,
        isFocusMode,
        isViewerReady,
        setLeftPanelOpen,
        clearFocusParcel,
    } = useViewer();

    // On a phone a panel has no expanded step: it would be no wider than compact.
    const panelsExpandable = !useScreenMatches(NARROW_SCREEN_QUERY);
    const onePanelOnly = useScreenMatches(ONE_PANEL_QUERY);

    // Local expanded state for left panel
    const [isLeftPanelExpanded, setIsLeftPanelExpanded] = useState(false);
    // Local expanded state for right panel
    const [isRightPanelExpanded, setIsRightPanelExpanded] = useState(false);

    // A panel closed by anything other than its own toggle (the other side opening,
    // focus mode) comes back compact, not in the size it had.
    useEffect(() => { if (!isLeftPanelOpen) setIsLeftPanelExpanded(false); }, [isLeftPanelOpen]);
    useEffect(() => { if (!isRightPanelOpen) setIsRightPanelExpanded(false); }, [isRightPanelOpen]);

    // Derived current state for left panel
    const sidebarState: SidebarState = !isLeftPanelOpen ? 'closed' : isLeftPanelExpanded ? 'expanded' : 'compact';
    // Derived current state for right panel
    const rightSidebarState: SidebarState = !isRightPanelOpen ? 'closed' : isRightPanelExpanded ? 'expanded' : 'compact';

    // Map SidebarShell state changes back to ViewerContext
    const handleLeftStateChange = useCallback((s: SidebarState) => {
        if (s === 'closed') { toggleLeftPanel(); setIsLeftPanelExpanded(false); }
        else if (s === 'compact') { if (!isLeftPanelOpen) toggleLeftPanel(); setIsLeftPanelExpanded(false); }
        else { if (!isLeftPanelOpen) toggleLeftPanel(); setIsLeftPanelExpanded(true); }
    }, [isLeftPanelOpen, toggleLeftPanel]);

    const handleRightStateChange = useCallback((s: SidebarState) => {
        if (s === 'closed') { toggleRightPanel(); setIsRightPanelExpanded(false); }
        else if (s === 'compact') { if (!isRightPanelOpen) toggleRightPanel(); setIsRightPanelExpanded(false); }
        else { if (!isRightPanelOpen) toggleRightPanel(); setIsRightPanelExpanded(true); }
    }, [isRightPanelOpen, toggleRightPanel]);

    // Vegetation layer removed - external modules handle this via slot system

    // Entity data for the map (still needed here for CesiumMap)
    const [robots, setRobots] = useState<Robot[]>([]);
    const [sensors, setSensors] = useState<Sensor[]>([]);
    const [parcels, setParcels] = useState<Parcel[]>([]);
    const [machines, setMachines] = useState<AgriculturalMachine[]>([]);
    const [livestock, setLivestock] = useState<LivestockAnimal[]>([]);
    const [weatherStations, setWeatherStations] = useState<WeatherStation[]>([]);
    const [crops, setCrops] = useState<any[]>([]);
    const [buildings, setBuildings] = useState<any[]>([]);
    const [trees, setTrees] = useState<any[]>([]); // OliveTree, AgriTree, FruitTree, Vine
    const [energyTrackers, setEnergyTrackers] = useState<any[]>([]); // SolarTracker + PhotovoltaicDevice + old AgriEnergyTracker / PhotovoltaicInstallation
    const [fieldPhotos, setFieldPhotos] = useState<FieldPhotoRecord[]>([]);
    const [farms, setFarms] = useState<any[]>([]);
    const [carouselIndex, setCarouselIndex] = useState<number | null>(null);

    // Shared timeline window + cursor reset on entity change. Here (always mounted), not in the
    // bottom panel, so opening/closing the panel never moves a user-set cursor.
    const timeline = useViewerTimelineRange(crops);

    // Normalize NGSI-LD entities whose attributes use full URIs (from SDM @context)
    // into short names expected by CesiumMap rendering code.
    const NGSILD_ATTR_URI_MAP: Record<string, string> = {
      'https://saref.etsi.org/saref4agri/Ref3DModel': 'ref3DModel',
      'https://saref.etsi.org/saref4agri/ModelScale': 'modelScale',
      'https://saref.etsi.org/saref4agri/ModelRotation': 'modelRotation',
      'https://schema.org/name': 'name',
    };
    const normalizeNgsiEntity = (entity: any): any => {
      const normalized = { ...entity };
      for (const [uri, short] of Object.entries(NGSILD_ATTR_URI_MAP)) {
        if (entity[uri] !== undefined && entity[short] === undefined) {
          normalized[short] = entity[uri];
        }
      }
      return normalized;
    };

    // UI state
    const [_isLoading, setIsLoading] = useState(true);
    const [isWizardOpen, setIsWizardOpen] = useState(false);
    // A new parcel asked for from another screen: the wizard opens on its outline step.
    // A new sensor asked for from the Sensors page: its own wizard, unchanged, with this map to place it on.
    const { request: newParcel, created: newParcelCreated, closed: newParcelClosed } = useNewParcelRequest(
        hasAnyRole(ENTITY_CREATOR_ROLES), hasAnyRole(DEVICE_CREATOR_ROLES),
    );
    useEffect(() => { if (newParcel) setIsWizardOpen(true); }, [newParcel]);
    // The drawing mode lives above this page: leaving the map mid-drawing must not carry it along.
    useEffect(() => () => cancelDrawing(), [cancelDrawing]);

    // Drawing state (for DRAW_PARCEL mode)
    const [drawnGeometry, setDrawnGeometry] = useState<GeoPolygon | null>(null);
    const [drawnArea, setDrawnArea] = useState<number | null>(null);
    const [cadastralData, setCadastralData] = useState<{
        reference: string;
        municipality?: string;
        province?: string;
        address?: string;
    } | null>(null);

    // Log modules for debugging
    useEffect(() => {
        logger.debug('[UnifiedViewer] Modules available:', modules?.length || 0);
        if (modules?.length > 0) {
            modules.forEach(m => {
                logger.debug(`  - ${m.name}: slots=`, m.viewerSlots ? Object.keys(m.viewerSlots) : 'none');
            });
        }
    }, [modules]);

    // Load all entities for the map
    const loadAllEntities = useCallback(async () => {
        setIsLoading(true);
        try {
            const results = await Promise.allSettled([
                api.getRobots().catch(() => []),
                api.getSensors().catch(() => []),
                api.getMachines().catch(() => []),
                api.getLivestock().catch(() => []),
                api.getWeatherStations().catch(() => []),
                parcelApi.getParcels().catch(() => []),
                api.getSDMEntityInstances('AgriCrop').catch(() => []),
                // Buildings: legacy AgriBuilding plus SDM Building (what the wizard creates)
                Promise.all([
                    api.getSDMEntityInstances('AgriBuilding').catch(() => []),
                    api.getSDMEntityInstances('Building').catch(() => []),
                ]).then(([legacy, sdm]) => [...legacy, ...sdm]),
                // Fetch tree/plant entities
                api.getSDMEntityInstances('OliveTree').catch(() => []),
                api.getSDMEntityInstances('AgriTree').catch(() => []),
                api.getSDMEntityInstances('FruitTree').catch(() => []),
                api.getSDMEntityInstances('Vine').catch(() => []),
                // Energy: SolarTracker and PhotovoltaicDevice (official), plus the old AgriEnergyTracker
                // and PhotovoltaicInstallation while their data exists
                api.getSDMEntityInstances('AgriEnergyTracker').catch(() => []),
                api.getSDMEntityInstances('https://saref.etsi.org/saref4agri/PhotovoltaicInstallation').catch(() => []),
                // Field photos (AgriParcelRecord with imageUrl)
                api.getSDMEntityInstances('AgriParcelRecord').catch(() => []),
                api.getSDMEntityInstances('AgriFarm').catch(() => []),
                // Individual plants (AgriPlant): drawn with the other trees
                api.getSDMEntityInstances('AgriPlant').catch(() => []),
                // Official GreenEnergy types
                api.getSDMEntityInstances('SolarTracker').catch(() => []),
                api.getSDMEntityInstances('PhotovoltaicDevice').catch(() => []),
            ]);

            const [robotsRes, sensorsRes, machinesRes, livestockRes, weatherRes, parcelsRes, cropsRes, buildingsRes,
                oliveTreeRes, agriTreeRes, fruitTreeRes, vineRes, energyTrackersRes, pvInstallationsRes,
                agriParcelRecordRes, agriFarmRes, agriPlantRes, solarTrackerRes, pvDeviceRes] = results;

            setRobots(robotsRes.status === 'fulfilled' ? robotsRes.value : []);
            setSensors(sensorsRes.status === 'fulfilled' ? sensorsRes.value : []);
            setMachines(machinesRes.status === 'fulfilled' ? machinesRes.value : []);
            setLivestock(livestockRes.status === 'fulfilled' ? livestockRes.value : []);
            setWeatherStations(weatherRes.status === 'fulfilled' ? weatherRes.value : []);
            setParcels(parcelsRes.status === 'fulfilled' ? parcelsRes.value : []);
            setCrops(cropsRes.status === 'fulfilled' ? cropsRes.value : []);
            setBuildings(buildingsRes.status === 'fulfilled' ? buildingsRes.value : []);


            // Combine all tree types into one array
            const allTrees = [
                ...(oliveTreeRes.status === 'fulfilled' ? oliveTreeRes.value : []),
                ...(agriTreeRes.status === 'fulfilled' ? agriTreeRes.value : []),
                ...(fruitTreeRes.status === 'fulfilled' ? fruitTreeRes.value : []),
                ...(vineRes.status === 'fulfilled' ? vineRes.value : []),
                ...(agriPlantRes.status === 'fulfilled' ? agriPlantRes.value : []),
            ];
            setTrees(allTrees);
            logger.debug('[UnifiedViewer] Trees loaded:', allTrees.length);

            const agriEnergyTrackers = energyTrackersRes.status === 'fulfilled' ? energyTrackersRes.value : [];
            const pvInstallations = (pvInstallationsRes.status === 'fulfilled' ? pvInstallationsRes.value : []).map(normalizeNgsiEntity);
            const solarTrackers = (solarTrackerRes.status === 'fulfilled' ? solarTrackerRes.value : []).map(normalizeNgsiEntity);
            const pvDevices = (pvDeviceRes.status === 'fulfilled' ? pvDeviceRes.value : []).map(normalizeNgsiEntity);
            setEnergyTrackers([...agriEnergyTrackers, ...solarTrackers, ...pvInstallations, ...pvDevices]);

            const rawAgriParcelRecords = agriParcelRecordRes.status === 'fulfilled' ? agriParcelRecordRes.value : [];
            setFieldPhotos(parseFieldPhotos(rawAgriParcelRecords));
            logger.debug('[UnifiedViewer] Field photos loaded:', rawAgriParcelRecords.length);

            const agriFarms = (agriFarmRes.status === 'fulfilled' ? agriFarmRes.value : []).map(normalizeNgsiEntity);
            setFarms(agriFarms);
            logger.debug('[UnifiedViewer] Farms loaded:', agriFarms.length);

            logger.debug('[UnifiedViewer] Entities loaded for map');
        } catch (error) {
            logger.error('[UnifiedViewer] Error loading entities:', error);
        } finally {
            setIsLoading(false);
        }
    }, []);

    useEffect(() => {
        loadAllEntities();
    }, [loadAllEntities]);

    // Elements created, changed or deleted (here, in the editor, or by a module): the map and the element list read again.
    const entitiesChanged = useEntitiesChanged(loadAllEntities);

    // Stable reference for map + context panel: avoids Cesium fly-to on unrelated viewer re-renders.
    const selectedEntityForMap = useMemo(() => {
        if (!selectedEntityId) return undefined;
        const allEntities = [
            ...parcels.map(p => ({ ...p, _type: 'parcel' as const })),
            ...robots.map(r => ({ ...r, _type: 'robot' as const })),
            ...sensors.map(s => ({ ...s, _type: 'sensor' as const })),
            ...machines.map(m => ({ ...m, _type: 'machine' as const })),
            ...weatherStations.map(w => ({ ...w, _type: 'weather' as const })),
            ...livestock.map(l => ({ ...l, _type: 'livestock' as const })),
        ];
        return allEntities.find(e => e.id === selectedEntityId);
    }, [selectedEntityId, parcels, robots, sensors, machines, weatherStations, livestock]);

    useDeepLinkSelection(selectedEntityForMap, isViewerReady, selectEntity);

    const windowedPhotos = useMemo(
      () => photosInWindow(photosByTag(fieldPhotos, photoTags), currentDate, photoWindowDays),
      [fieldPhotos, currentDate, photoWindowDays, photoTags],
    );

    // Handle drawing completion (for DRAW_PARCEL mode)
    const handleDrawingComplete = useCallback((geometry: GeoPolygon, area: number | null) => {
        setDrawnGeometry(geometry);
        setDrawnArea(area);
        // Keep in DRAW_PARCEL mode - user can accept or cancel via toolbar
        // Form will be shown in right panel
    }, []);

    // Handle accept drawing (save parcel)
    const handleAcceptDrawing = useCallback(async () => {
        if (drawnGeometry) {
            // Form submission is handled by ParcelForm component
            // This will be called after form is submitted
            logger.debug('[UnifiedViewer] Drawing accepted, form will handle save');
        }
    }, [drawnGeometry]);

    // Handle cancel drawing
    const handleCancelDrawing = useCallback(() => {
        setDrawnGeometry(null);
        setDrawnArea(null);
        setCadastralData(null);
        resetMapMode();
    }, [resetMapMode]);

    // Handle map click for SELECT_CADASTRAL mode
    const handleMapClickForCadastral = useCallback(async (lat: number, lon: number) => {
        if (mapMode !== 'SELECT_CADASTRAL') return;

        try {
            logger.debug('[UnifiedViewer] Querying cadastral service:', { lon, lat });
            const cadastralData = await cadastralApi.queryByCoordinates(lon, lat);

            if (cadastralData.cadastralReference) {
                const hasGeometry = cadastralData.geometry &&
                    cadastralData.geometry.type === 'Polygon' &&
                    cadastralData.geometry.coordinates &&
                    cadastralData.geometry.coordinates.length > 0;

                if (hasGeometry && cadastralData.geometry) {
                    // Calculate area
                    const areaHectares = calculatePolygonAreaHectares(cadastralData.geometry);
                    setDrawnGeometry(cadastralData.geometry);
                    setDrawnArea(areaHectares);
                    setCadastralData({
                        reference: cadastralData.cadastralReference,
                        municipality: cadastralData.municipality,
                        province: cadastralData.province,
                        address: cadastralData.address,
                    });
                    // Switch to DRAW_PARCEL mode to show form
                    setMapMode('DRAW_PARCEL');
                } else {
                    // No geometry: show cadastral data and allow manual drawing
                    setCadastralData({
                        reference: cadastralData.cadastralReference,
                        municipality: cadastralData.municipality,
                        province: cadastralData.province,
                        address: cadastralData.address,
                    });
                    setMapMode('DRAW_PARCEL');
                }
            } else {
                showNotification({ type: 'error', message: t('viewer.cadastral.not_found') });
            }
        } catch (error: any) {
            logger.error('[UnifiedViewer] Error querying cadastral:', error);
            toast.error(failureMessage(t, error, t('viewer.cadastral.error')));
        }
    }, [mapMode, setMapMode, t, toast, showNotification]);

    // Handle map click for PICK_LOCATION mode
    const handleMapClickForPicking = useCallback((lat: number, lon: number) => {
        if (mapMode === 'PICK_LOCATION' && pickingCallback) {
            pickingCallback(lat, lon);
            // Reset to view mode (which will show the modal again)
            cancelPicking();
        }
    }, [mapMode, pickingCallback, cancelPicking]);

    // Handle generic drawing completion (for EntityWizard)
    const handleGenericDrawingComplete = useCallback((geometry: any, _area: number | null) => {
        if (drawingCallback) {
            drawingCallback(geometry);
        }
        resetMapMode();
    }, [drawingCallback, resetMapMode]);

    // Handle parcel form save
    const handleParcelFormSave = useCallback(async (data: Partial<Parcel>) => {
        if (!drawnGeometry) {
            logger.error('[UnifiedViewer] No geometry to save');
            return;
        }

        try {
            const geometry: GeoPolygon = {
                type: 'Polygon',
                coordinates: drawnGeometry.coordinates,
            };

            // Calculate municipality from geometry if not provided
            let municipality = data.municipality || cadastralData?.municipality;
            let province = data.province || cadastralData?.province;

            if (geometry.coordinates && geometry.coordinates[0] && geometry.coordinates[0].length > 0) {
                const ring = geometry.coordinates[0];
                let sumLon = 0;
                let sumLat = 0;
                let count = 0;

                ring.forEach((point: number[]) => {
                    if (point && point.length >= 2 && typeof point[0] === 'number' && typeof point[1] === 'number') {
                        sumLon += point[0];
                        sumLat += point[1];
                        count++;
                    }
                });

                if (count > 0 && (!municipality || municipality === 'Abaigar')) {
                    const centroid = { lat: sumLat / count, lon: sumLon / count };
                    try {
                        const municipalityData = await api.getNearestMunicipality(centroid.lat, centroid.lon);
                        if (municipalityData && municipalityData.municipality) {
                            municipality = municipalityData.municipality.name;
                            province = municipalityData.municipality.province || province;
                        }
                    } catch (err) {
                        logger.error('[UnifiedViewer] Error calculating municipality:', err);
                    }
                }
            }

            const newParcel: Partial<Parcel> = {
                name: data.name,
                geometry: geometry,
                area: drawnArea || 0,
                cropType: data.cropType,
                municipality: municipality || '',
                province: province || '',
                notes: data.notes,
                cadastralReference: cadastralData?.reference || data.cadastralReference,
                category: 'cadastral',
            };

            await parcelApi.createParcel(newParcel);
            logger.debug('[UnifiedViewer] Parcel created successfully');

            // Reload parcels
            await entitiesChanged();

            // Reset state
            handleCancelDrawing();
        } catch (error: any) {
            logger.error('[UnifiedViewer] Error creating parcel:', error);
            toast.error(failureMessage(t, error, t('parcel.save_error'), { withStatedReason: true }));
            throw error;
        }
    }, [drawnGeometry, drawnArea, cadastralData, entitiesChanged, handleCancelDrawing, t, toast]);


    // Handle map entity selection
    const handleEntityMapSelect = useCallback((entity: { id: string; type: string }) => {
        logger.debug('[UnifiedViewer] Map entity selected:', entity);
        if (entity.type === 'AgriParcelRecord') {
            const i = windowedPhotos.findIndex(p => p.id === entity.id);
            if (i >= 0) setCarouselIndex(i);
            return;
        }
        selectEntity(entity.id, entity.type);
    }, [selectEntity, windowedPhotos]);

    // Scopes 'viewer'/'viewer-light' via data-theme on this subtree only (see
    // ThemeProvider in design-tokens) — the page root's own data-theme write
    // (ThemeContext.applyTheme) stays untouched, so other routes are unaffected.
    const { profile } = useViewerProfile();

    // Focus mode entity filtering (React props layer — reactively safe)
    const displayParcels = isFocusMode && focusParcelId
        ? parcels.filter(p => p.id === focusParcelId)
        : parcels;
    const displaySensors = isFocusMode && focusParcelId
        ? sensors.filter(s => isRelatedToParcel(s, focusParcelId))
        : sensors;
    const sensorMarks = useSensorMarks(sensors, isLayerActive('sensors'));
    const displayMachines = isFocusMode && focusParcelId
        ? machines.filter(m => isRelatedToParcel(m, focusParcelId))
        : machines;
    const displayRobots = isFocusMode && focusParcelId
        ? robots.filter(r => isRelatedToParcel(r, focusParcelId))
        : robots;
    const displayLivestock = isFocusMode && focusParcelId
        ? livestock.filter(l => isRelatedToParcel(l, focusParcelId))
        : livestock;
    const displayWeatherStations = isFocusMode && focusParcelId
        ? weatherStations.filter(w => isRelatedToParcel(w, focusParcelId))
        : weatherStations;
    const displayCrops = isFocusMode && focusParcelId
        ? crops.filter(c => isRelatedToParcel(c, focusParcelId))
        : crops;
    const displayBuildings = isFocusMode && focusParcelId
        ? buildings.filter(b => isRelatedToParcel(b, focusParcelId))
        : buildings;

    // Collapse left panel when entering focus mode, restore when exiting
    // preFocusLeftPanelOpen tracks the pre-focus state.
    // null = never saved (initial mount or focus was never entered).
    // boolean = saved pre-focus state (panel was open/closed before focus).
    const preFocusLeftPanelOpen = useRef<boolean | null>(null);
    // Read at restore time only; not a reason to re-run the effect.
    const rightPanelKeepsItsPlace = useRef(false);
    rightPanelKeepsItsPlace.current = onePanelOnly && isRightPanelOpen;
    useEffect(() => {
        if (isFocusMode) {
            // Save pre-focus state ONCE when entering focus mode.
            // isLeftPanelOpen is NOT in deps — prevents cascading re-runs
            // from overwriting the saved value when setLeftPanelOpen(false)
            // triggers a re-render.
            if (preFocusLeftPanelOpen.current === null) {
                preFocusLeftPanelOpen.current = isLeftPanelOpen;
            }
            setLeftPanelOpen(false);
        } else if (preFocusLeftPanelOpen.current !== null) {
            // Only restore if we actually saved a pre-focus state.
            // Prevents setLeftPanelOpen(false) on initial mount (bug fix).
            // Where only one panel fits, an open right panel is not pushed out.
            if (!rightPanelKeepsItsPlace.current) setLeftPanelOpen(preFocusLeftPanelOpen.current);
            preFocusLeftPanelOpen.current = null;
        }
    }, [isFocusMode, setLeftPanelOpen]);

    // ESC key exits focus mode
    useEffect(() => {
        if (!isFocusMode) return;

        const handleKeyDown = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                clearFocusParcel();
            }
        };

        window.addEventListener('keydown', handleKeyDown);
        return () => window.removeEventListener('keydown', handleKeyDown);
    }, [isFocusMode]);

    return (
        <ThemeProvider profile={profile}>
        <div className="fixed inset-0 w-full h-full overflow-hidden bg-nkz-surface-sunken">
            {/* Floating Header - Logo with dropdown menu + controls; right strip includes Layers + Theme + Language */}
            <ViewerHeader />

            {/* Map Toolbar - Contextual toolbar for drawing/editing modes */}
            {mapMode === 'PICK_LOCATION' && (
                <div className="absolute top-20 left-1/2 transform -translate-x-1/2 z-50">
                    <div className={`${overlayPanel.base} px-6 py-3 rounded-full flex items-center gap-4`}>
                        <p className="text-nkz-text-secondary font-medium">{t('viewer.drawing.pick_location')}</p>
                        <Button
                            onClick={cancelPicking}
                            className="bg-nkz-surface-sunken hover:bg-nkz-border text-nkz-text-secondary px-3 py-1 rounded-full text-sm font-medium transition-colors"
                        >
                            {t('cancel')}
                        </Button>
                    </div>
                </div>
            )}

            <ModulePickBar />

            <MapToolbar
                onAccept={mapMode === 'DRAW_PARCEL' ? handleAcceptDrawing : undefined}
                onCancel={handleCancelDrawing}
                onUndo={mapMode === 'DRAW_PARCEL' ? () => logger.debug('Undo') : undefined}
                onClear={mapMode === 'DRAW_PARCEL' ? () => {
                    setDrawnGeometry(null);
                    setDrawnArea(null);
                } : undefined}
            />

            {/* CesiumMap - Full background (no padding, header floats over) */}
            <div className="absolute inset-0">
                <CesiumMap
                    title=""
                    height="h-full"
                    showControls={true}
                    renderMapLayerSlot={false}
                    parcels={isLayerActive('parcels') ? displayParcels : []}
                    robots={isLayerActive('robots') ? displayRobots : []}
                    sensors={isLayerActive('sensors') ? displaySensors : []}
                    sensorMarks={sensorMarks}
                    machines={isLayerActive('machines') ? displayMachines : []}
                    livestock={isLayerActive('livestock') ? displayLivestock : []}
                    weatherStations={isLayerActive('weather') ? displayWeatherStations : []}
                    crops={isLayerActive('crops') ? displayCrops : []}
                    buildings={isLayerActive('buildings') ? displayBuildings : []}
                    trees={isFocusMode && focusParcelId ? trees.filter(t => isRelatedToParcel(t, focusParcelId)) : trees}
                    energyTrackers={isFocusMode && focusParcelId ? energyTrackers.filter(e => isRelatedToParcel(e, focusParcelId)) : energyTrackers}
                    enable3DTerrain={true}
                    terrainProvider="auto"
                    selectedEntity={selectedEntityForMap}
                    // vegetationLayerConfig removed - modules use slot system
                    // Disable entity selection when in drawing/editing/placement modes.
                    // 'picker' mode disables entity selection click handler, preventing
                    // interference with drawing overlays (MapDrawingOverlay).
                    mode={mapMode === 'VIEW' ? 'view' : 'picker'}
                    onMapClick={mapMode === 'SELECT_CADASTRAL' ? handleMapClickForCadastral : mapMode === 'PICK_LOCATION' ? handleMapClickForPicking : undefined}
                    fieldPhotos={isLayerActive('fieldPhotos') ? windowedPhotos : []}
                    farms={farms}
                    onEntitySelect={handleEntityMapSelect}
                    focusParcelId={isFocusMode ? focusParcelId : null}
                />

                {/* Map Layer Slot - Dynamic widgets overlaying the map (Search, Controls, etc.) */}
                <div className="absolute inset-0 pointer-events-none z-10">
                    <Suspense fallback={null}>
                        <SlotRenderer slot="map-layer" className="w-full h-full pointer-events-none [&>*]:pointer-events-auto" inline={false} />
                    </Suspense>
                </div>

                {/* Drawing Overlay - Only active in DRAW_PARCEL mode */}
                {mapMode === 'DRAW_PARCEL' && (
                    <MapDrawingOverlay
                        enabled={true}
                        onComplete={handleDrawingComplete}
                        onCancel={handleCancelDrawing}
                    />
                )}
                {/* Generic Drawing Overlay - Active in DRAW_GEOMETRY mode */}
                {mapMode === 'DRAW_GEOMETRY' && (
                    <MapDrawingOverlay
                        enabled={true}
                        drawingType={drawingType || 'Polygon'}
                        onComplete={handleGenericDrawingComplete}
                        onCancel={resetMapMode}
                    />
                )}
            </div>

            {/* Left Panel — Entity Tree, floating over Cesium */}
            <div className="absolute top-14 left-0 bottom-4 z-nkz-rail pointer-events-none">
                <SidebarShell
                    side="left"
                    state={sidebarState}
                    onStateChange={handleLeftStateChange}
                    variant="solid"
                    expandable={panelsExpandable}
                    labels={{
                        openLabel: t('viewer.sidebar.open'),
                        expandLabel: t('viewer.sidebar.expand'),
                        closeLabel: t('viewer.sidebar.close'),
                        openTooltip: t('viewer.sidebar.open'),
                        expandTooltip: t('viewer.sidebar.expand_tooltip'),
                        closeTooltip: t('viewer.sidebar.close'),
                    }}
                >
                    <SidebarShell.Pinned>
                        <Suspense fallback={<PanelLoadingFallback />}>
                            <SlotRenderer
                                slot="entity-tree"
                                className="flex-1 flex flex-col"
                                additionalProps={{ onAddEntity: () => setIsWizardOpen(true) }}
                            />
                        </Suspense>
                    </SidebarShell.Pinned>
                </SidebarShell>
            </div>

            {/* Right Panel — Context/Details, floating over Cesium */}
            <div className="absolute top-14 right-0 bottom-4 z-nkz-rail pointer-events-none">
                <SidebarShell
                    side="right"
                    state={rightSidebarState}
                    onStateChange={handleRightStateChange}
                    variant="solid"
                    expandable={panelsExpandable}
                    labels={{
                        openLabel: t('viewer.sidebar.open'),
                        expandLabel: t('viewer.sidebar.expand'),
                        closeLabel: t('viewer.sidebar.close'),
                        openTooltip: t('viewer.sidebar.open'),
                        expandTooltip: t('viewer.sidebar.expand_tooltip'),
                        closeTooltip: t('viewer.sidebar.close'),
                    }}
                >
                    {mapMode === 'DRAW_PARCEL' && drawnGeometry ? (
                        <div className="flex-1 overflow-y-auto p-4">
                            <h3 className="text-lg font-semibold text-nkz-text-primary mb-2">{t('viewer.parcel.new_parcel')}</h3>
                            {cadastralData && (
                                <p className="text-sm text-nkz-text-secondary mb-2">
                                    {t('viewer.parcel.cadastral_data', { reference: cadastralData.reference })}
                                </p>
                            )}
                            {drawnArea && (
                                <p className="text-sm text-nkz-text-secondary">
                                    {t('viewer.parcel.area', { area: drawnArea.toFixed(2) })}
                                </p>
                            )}
                            <ParcelForm
                                initialData={cadastralData ? {
                                    id: '',
                                    name: cadastralData.reference,
                                    cadastralReference: cadastralData.reference,
                                    municipality: cadastralData.municipality || '',
                                    province: cadastralData.province || '',
                                    cropType: '',
                                    notes: '',
                                    area: drawnArea || 0,
                                    geometry: drawnGeometry,
                                } as Parcel : null}
                                geometry={drawnGeometry}
                                onSave={handleParcelFormSave}
                                onCancel={handleCancelDrawing}
                                mode="create"
                            />
                        </div>
                    ) : (
                        <Suspense fallback={<PanelLoadingFallback />}>
                            <div className="flex-1 min-h-0 overflow-y-auto p-2">
                                {/* Per-module switches: show/hide each module in the viewer */}
                                <ViewerModulesSection />
                                {/* Focus toggle button — only visible for parcels */}
                                <ParcelFocusButton className="mb-3" />
                                <SlotRenderer
                                    slot="context-panel"
                                    className="flex flex-col gap-3"
                                    moduleChrome
                                    additionalProps={{ entityData: selectedEntityForMap }}
                                    resetKeys={selectedEntityId ? [selectedEntityId] : []}
                                />
                                <HiddenModulesRow />
                            </div>
                        </Suspense>
                    )}
                </SidebarShell>
            </div>

            {/* Bottom Panel - Timeline (uses SlotRenderer) */}
            <div
                className="absolute right-4 bottom-0 z-30 transition-all duration-500 ease-in-out"
                style={bottomBarInsets(sidebarState, rightSidebarState, onePanelOnly)}
            >
                <Button variant="ghost"
                    onClick={toggleBottomPanel}
                    className={`absolute -top-2 left-1/2 -translate-x-1/2 -translate-y-full z-40 px-4 py-1 rounded-t-lg ${overlayPanel.base} hover:bg-nkz-surface-sunken transition-all text-xs text-nkz-text-secondary flex items-center gap-1`}
                >
                    {isBottomPanelOpen ? <ChevronDown className="w-3 h-3" /> : <ChevronUp className="w-3 h-3" />}
                    {t('viewer.timeline.button')}
                </Button>

                {isBottomPanelOpen && (
                    // Module widgets stack full-width above the core date controls.
                    // The height follows the content up to a cap, then scrolls, so
                    // a module never spills over the map.
                    <div className={`mb-4 rounded-xl ${overlayPanel.base} flex flex-col overflow-hidden`}>
                        <Suspense fallback={<PanelLoadingFallback />}>
                            <div className="overflow-y-auto max-h-[30vh] sm:max-h-[40vh] min-h-0 border-b border-nkz-border">
                                <ViewerTimeline range={timeline.range} source={timeline.source} today={timeline.today} />
                                <SlotRenderer slot="bottom-panel" className="flex flex-col gap-2 p-2" />
                            </div>
                        </Suspense>
                        <div className="py-2">
                            <CoreTimelineControls />
                        </div>
                    </div>
                )}
            </div>

            {/* Field Photo Carousel Overlay */}
                {carouselIndex !== null && (
                    <FieldPhotoCarousel
                        photos={windowedPhotos}
                        index={carouselIndex}
                        onIndexChange={setCarouselIndex}
                        onClose={() => setCarouselIndex(null)}
                    />
                )}

            {/* Entity Wizard Modal */}
            <EntityWizard
                isOpen={isWizardOpen}
                {...wizardStartFor(newParcel)}
                onClose={() => {
                    // Nothing half drawn stays on the map, and a person sent here goes back where they came from.
                    // (unless they created the parcel: then they stay on the map, where it now is).
                    cancelDrawing();
                    setIsWizardOpen(false);
                    newParcelClosed();
                }}
                onSuccess={() => {
                    entitiesChanged();
                    newParcelCreated();
                }}
                onParcelCreated={(parcel) => {
                    selectEntity(parcel.id, 'AgriParcel');
                    toast.success(t('wizard.outline.created', { name: parcel.name }));
                }}
            />

            {/* 3D Model Placement Toolbar - Floating action bar */}
            <PlacementToolbar
                onConfirm={() => {
                    // Reload entities after placement
                    entitiesChanged();
                }}
                onCancel={() => {
                    // Nothing extra needed, context handles state reset
                }}
            />
        </div>
        </ThemeProvider>
    );
};

/** Main UnifiedViewer with SlotRegistryProvider wrapper */
export const UnifiedViewer: React.FC = () => {
    // The element list's memory belongs to the signed-in person and their organisation.
    const { user, tenantId } = useAuth();
    return (
        <SlotRegistryProvider respectViewerChoices>
            <AssetListMemoryProvider owner={`${tenantId}:${user?.id ?? ''}`}>
                <UnifiedViewerInner />
            </AssetListMemoryProvider>
        </SlotRegistryProvider>
    );
};

export default UnifiedViewer;
