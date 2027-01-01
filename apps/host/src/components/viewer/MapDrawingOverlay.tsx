// =============================================================================
// Map Drawing Overlay - Generic Drawing Tool for Unified Viewer
// =============================================================================
// Overlay component that adds generic drawing capabilities to an existing CesiumMap.
// Uses the viewer from ViewerContext instead of creating its own.

import React, { useEffect, useRef, useCallback, useState } from 'react';
import { Button } from '@nekazari/ui-kit';
import { useViewer } from '@/context/ViewerContext';
import { useI18n } from '@/context/I18nContext';
import type { Point } from 'geojson';
import { calculatePolygonAreaHectares } from '@/utils/geo';

interface MapDrawingOverlayProps {
    /** Callback when drawing is complete */
    onComplete: (geometry: any, areaHectares: number | null) => void;
    /** Callback when drawing is cancelled */
    onCancel?: () => void;
    /** Whether drawing is enabled */
    enabled: boolean;
    /** Type of geometry to draw */
    drawingType?: 'Point' | 'Polygon' | 'LineString' | 'MultiLineString';
}

export const MapDrawingOverlay: React.FC<MapDrawingOverlayProps> = ({
    onComplete,
    onCancel,
    enabled,
    drawingType = 'Polygon', // Default to Polygon for backward compatibility
}) => {
    const { cesiumViewer } = useViewer();
    const handlerRef = useRef<any>(null);
    const drawingEntityRef = useRef<any>(null);
    const dynamicHierarchyRef = useRef<any>(null); // For Polygons
    const dynamicPositionsRef = useRef<any>(null); // For Lines
    const dynamicPointRef = useRef<any>(null);
    const rubberBandEntityRef = useRef<any>(null);  // Rubber-band preview line
    const cursorPositionRef = useRef<any>(null);    // Current cursor Cartesian3
    const pointEntitiesRef = useRef<any[]>([]);
    const cartesianPositionsRef = useRef<any[]>([]);
    const clickTimestampsRef = useRef<number[]>([]);  // Timestamps for each LEFT_CLICK, for double-click cleanup
    const isDrawingRef = useRef(false);
    // Points placed so far, and the way to finish: for the buttons, which a touch screen needs
    // (it has no right click, and a double tap does not reach the map as a double click).
    const [pointCount, setPointCount] = useState(0);
    const finishRef = useRef<(() => void) | null>(null);

    // Cleanup function
    const cleanup = useCallback(() => {
        if (handlerRef.current) {
            handlerRef.current.destroy();
            handlerRef.current = null;
        }
        if (drawingEntityRef.current && cesiumViewer) {
            cesiumViewer.entities.remove(drawingEntityRef.current);
            drawingEntityRef.current = null;
        }
        if (dynamicHierarchyRef.current) {
            dynamicHierarchyRef.current = null;
        }
        if (dynamicPositionsRef.current) {
            dynamicPositionsRef.current = null;
        }
        if (dynamicPointRef.current && cesiumViewer) {
            cesiumViewer.entities.remove(dynamicPointRef.current);
            dynamicPointRef.current = null;
        }
        if (rubberBandEntityRef.current && cesiumViewer) {
            cesiumViewer.entities.remove(rubberBandEntityRef.current);
            rubberBandEntityRef.current = null;
        }
        cursorPositionRef.current = null;
        pointEntitiesRef.current.forEach(point => {
            if (cesiumViewer) {
                cesiumViewer.entities.remove(point);
            }
        });
        pointEntitiesRef.current = [];
        cartesianPositionsRef.current = [];
        clickTimestampsRef.current = [];
        isDrawingRef.current = false;
        finishRef.current = null;
        setPointCount(0);
    }, [cesiumViewer]);

    // Setup drawing handler
    useEffect(() => {
        if (!enabled || !cesiumViewer) {
            cleanup();
            return;
        }


        const Cesium = window.Cesium;
        if (!Cesium || cesiumViewer.isDestroyed()) {
            return;
        }

        const viewer = cesiumViewer;
        isDrawingRef.current = true;

        // Clean up any existing handler first
        if (handlerRef.current) {
            handlerRef.current.destroy();
        }

        // Create handler for drawing
        handlerRef.current = new Cesium.ScreenSpaceEventHandler(viewer.scene.canvas);

        // Rubber-band: dynamic preview line from last placed point to cursor
        if (drawingType !== 'Point') {
            const rubberBandPositions = new Cesium.CallbackProperty(() => {
                if (cartesianPositionsRef.current.length === 0 || !cursorPositionRef.current) return [];
                const last = cartesianPositionsRef.current[cartesianPositionsRef.current.length - 1];
                return [last, cursorPositionRef.current];
            }, false);
            rubberBandEntityRef.current = viewer.entities.add({
                polyline: {
                    positions: rubberBandPositions,
                    width: 2,
                    material: new Cesium.PolylineDashMaterialProperty({
                        color: Cesium.Color.WHITE.withAlpha(0.8),
                        dashLength: 8,
                    }),
                    clampToGround: true,
                },
            });
        }

        // Left click: Add point
        handlerRef.current.setInputAction((click: any) => {
            if (!isDrawingRef.current) return;

            // pickPosition accounts for terrain elevation (accurate).
            // Fallback to pickEllipsoid when depth buffer is unavailable.
            let cartesian = viewer.scene.pickPosition(click.position);
            if (!cartesian) {
                cartesian = viewer.camera.pickEllipsoid(click.position);
                if (!cartesian) return;
            }

            cartesianPositionsRef.current.push(cartesian);
            clickTimestampsRef.current.push(Date.now());

            // Add point marker (no CLAMP_TO_GROUND to avoid terrain-load jitter)
            const pointEntity = viewer.entities.add({
                position: cartesian,
                point: {
                    pixelSize: 10,
                    color: Cesium.Color.YELLOW,
                    outlineColor: Cesium.Color.BLACK,
                    outlineWidth: 2,
                },
            });
            pointEntitiesRef.current.push(pointEntity);
            setPointCount(cartesianPositionsRef.current.length);

            // Handle Point type: Single click finishes
            if (drawingType === 'Point') {
                const cartographic = Cesium.Cartographic.fromCartesian(cartesian);
                const lon = Cesium.Math.toDegrees(cartographic.longitude);
                const lat = Cesium.Math.toDegrees(cartographic.latitude);

                const geometry: Point = {
                    type: 'Point',
                    coordinates: [lon, lat]
                };

                cleanup();
                onComplete(geometry, null);
                return;
            }

            // Update drawing entity — Polygon needs 3 points minimum (valid polygon),
            // Lines need 2. Before that, the rubber-band line provides visual feedback.
            const minPoints = drawingType === 'Polygon' ? 3 : 2;

            if (cartesianPositionsRef.current.length >= minPoints) {
                if (!drawingEntityRef.current) {
                    if (drawingType === 'Polygon') {
                        dynamicHierarchyRef.current = new Cesium.CallbackProperty(() => {
                            return new Cesium.PolygonHierarchy(cartesianPositionsRef.current);
                        }, false);

                        // No classificationType during drawing to avoid terrain tile
                        // loading that causes camera/view jitter.
                        drawingEntityRef.current = viewer.entities.add({
                            polygon: {
                                hierarchy: dynamicHierarchyRef.current,
                                material: Cesium.Color.YELLOW.withAlpha(0.3),
                                outline: true,
                                outlineColor: Cesium.Color.YELLOW,
                                outlineWidth: 2,
                            },
                        });
                    } else { // LineString or MultiLineString
                        dynamicPositionsRef.current = new Cesium.CallbackProperty(() => {
                            return cartesianPositionsRef.current;
                        }, false);

                        drawingEntityRef.current = viewer.entities.add({
                            polyline: {
                                positions: dynamicPositionsRef.current,
                                width: 3,
                                material: Cesium.Color.YELLOW,
                                clampToGround: true,
                            }
                        });
                    }
                }
                // No else needed, CallbackProperty handles updates automatically
            }

            viewer.scene.requestRender();
        }, Cesium.ScreenSpaceEventType.LEFT_CLICK);

        // Right click: Complete drawing (Polygon/Line)
        if (drawingType !== 'Point') {
            const finish = () => {
                if (!isDrawingRef.current) return;

                const minPoints = drawingType === 'Polygon' ? 3 : 2;
                if (cartesianPositionsRef.current.length < minPoints) return;

                // Convert points to coordinates
                const coordinates = cartesianPositionsRef.current.map(cartesian => {
                    const cartographic = Cesium.Cartographic.fromCartesian(cartesian);
                    return [
                        Cesium.Math.toDegrees(cartographic.longitude),
                        Cesium.Math.toDegrees(cartographic.latitude)
                    ];
                });

                let geometry: any;
                let areaHectares: number | null = null;

                if (drawingType === 'Polygon') {
                    // Close polygon
                    if (coordinates.length > 0) {
                        const first = coordinates[0];
                        const last = coordinates[coordinates.length - 1];
                        if (first[0] !== last[0] || first[1] !== last[1]) {
                            coordinates.push([first[0], first[1]]);
                        }
                    }
                    geometry = {
                        type: 'Polygon',
                        coordinates: [coordinates],
                    };
                    areaHectares = calculatePolygonAreaHectares(geometry);
                } else if (drawingType === 'LineString') {
                    geometry = {
                        type: 'LineString',
                        coordinates: coordinates,
                    };
                } else if (drawingType === 'MultiLineString') {
                    geometry = {
                        type: 'MultiLineString',
                        coordinates: [coordinates],
                    };
                }

                cleanup();
                onComplete(geometry, areaHectares);
            };
            finishRef.current = finish;
            handlerRef.current.setInputAction(finish, Cesium.ScreenSpaceEventType.RIGHT_CLICK);

            // Double-click: finish polygon (alternative to right-click)
            // Cesium event order for a double-click varies by version:
            //   Order A: LEFT_CLICK → LEFT_DOUBLE_CLICK → LEFT_CLICK
            //   Order B: LEFT_CLICK → LEFT_CLICK → LEFT_DOUBLE_CLICK
            // Use timestamps to remove all spurious LEFT_CLICK points that fired within the
            // double-click window. Points fired AFTER cleanup() are already blocked by
            // isDrawingRef.current = false in the LEFT_CLICK handler.
            if (drawingType === 'Polygon') {
                handlerRef.current.setInputAction(() => {
                    if (!isDrawingRef.current) return;

                    // Remove any LEFT_CLICK points added within the double-click time window.
                    // These are spurious clicks that are part of the double-click gesture itself.
                    const now = Date.now();
                    const DOUBLE_CLICK_WINDOW_MS = 400;
                    while (
                        clickTimestampsRef.current.length > 0 &&
                        now - clickTimestampsRef.current[clickTimestampsRef.current.length - 1] < DOUBLE_CLICK_WINDOW_MS
                    ) {
                        clickTimestampsRef.current.pop();
                        const lastPoint = pointEntitiesRef.current.pop();
                        if (lastPoint && cesiumViewer) {
                            cesiumViewer.entities.remove(lastPoint);
                        }
                        cartesianPositionsRef.current.pop();
                    }
                    setPointCount(cartesianPositionsRef.current.length);

                    if (cartesianPositionsRef.current.length < 3) return;

                    const coordinates = cartesianPositionsRef.current.map(cartesian => {
                        const cartographic = Cesium.Cartographic.fromCartesian(cartesian);
                        return [
                            Cesium.Math.toDegrees(cartographic.longitude),
                            Cesium.Math.toDegrees(cartographic.latitude)
                        ];
                    });
                    coordinates.push([coordinates[0][0], coordinates[0][1]]);
                    const geometry = { type: 'Polygon' as const, coordinates: [coordinates] };
                    const areaHectares = calculatePolygonAreaHectares(geometry);
                    cleanup();
                    onComplete(geometry, areaHectares);
                }, Cesium.ScreenSpaceEventType.LEFT_DOUBLE_CLICK);
            }

            // Mouse move: Preview
            handlerRef.current.setInputAction((movement: any) => {
                if (!isDrawingRef.current || cartesianPositionsRef.current.length === 0) return;

                // pickPosition for terrain accuracy, fallback to pickEllipsoid
                let cartesian = viewer.scene.pickPosition(movement.endPosition);
                if (!cartesian) {
                    cartesian = viewer.camera.pickEllipsoid(movement.endPosition);
                }
                if (!cartesian) return;

                // Update rubber-band cursor target
                cursorPositionRef.current = cartesian;

                // Show dynamic cursor point
                if (!dynamicPointRef.current) {
                    dynamicPointRef.current = viewer.entities.add({
                        position: cartesian,
                        point: {
                            pixelSize: 8,
                            color: Cesium.Color.CYAN,
                            outlineColor: Cesium.Color.BLACK,
                            outlineWidth: 1,
                        },
                    });
                } else {
                    dynamicPointRef.current.position = cartesian;
                }

                viewer.scene.requestRender();
            }, Cesium.ScreenSpaceEventType.MOUSE_MOVE);
        }

        return cleanup;
    }, [enabled, cesiumViewer, onComplete, cleanup, drawingType]);

    // Cleanup on unmount
    useEffect(() => {
        return cleanup;
    }, [cleanup]);

    const { t } = useI18n();

    // Render instructions
    if (!enabled) return null;

    const getInstructions = () => {
        switch (drawingType) {
            case 'Point': return t('viewer.drawing.point_instruction');
            case 'Polygon': return t('viewer.drawing.polygon_instruction');
            case 'LineString': return t('viewer.drawing.linestring_instruction');
            case 'MultiLineString': return t('viewer.drawing.multilinestring_instruction');
            default: return t('viewer.drawing.default_instruction');
        }
    };

    const minPoints = drawingType === 'Polygon' ? 3 : 2;

    return (
        <div className="absolute top-20 left-1/2 transform -translate-x-1/2 w-max max-w-[min(28rem,calc(100vw-2rem))] bg-nkz-surface border border-nkz-border px-4 py-2 rounded-lg shadow-lg z-50 pointer-events-none">
            <p className="text-sm font-medium text-nkz-text-primary flex items-center gap-2">
                <span className="w-2 h-2 shrink-0 rounded-full bg-nkz-info animate-pulse"></span>
                {getInstructions()}
            </p>
            <p className="text-xs text-nkz-muted mt-1 text-center">
                {drawingType === 'Polygon' ? t('viewer.drawing.drawing_outline') : t('viewer.drawing.type_label', { type: drawingType })}
            </p>
            <div className="mt-2 flex justify-center gap-2 pointer-events-auto">
                {drawingType !== 'Point' && (
                    <Button
                        type="button"
                        variant="primary"
                        size="sm"
                        disabled={pointCount < minPoints}
                        onClick={() => finishRef.current?.()}
                    >
                        {t(drawingType === 'Polygon' ? 'viewer.drawing.close_outline' : 'viewer.drawing.finish')}
                    </Button>
                )}
                <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => { cleanup(); onCancel?.(); }}
                >
                    {t('viewer.drawing.cancel')}
                </Button>
            </div>
        </div>
    );
};
