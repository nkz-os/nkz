/**
 * GeometryEditor - Professional Cesium-based geometry drawing component
 * 
 * Supports:
 * - Point: Single click
 * - Polygon: Multiple clicks, auto-close
 * - LineString: Multiple clicks
 * - MultiLineString: Multiple lines
 * - Parent geometry visualization (for hierarchy validation)
 * - Real-time validation feedback
 */

import React, { useEffect, useRef, useState, useCallback } from 'react';
import { Eraser, RotateCcw, CheckCircle2, AlertCircle, MapPin, PenTool } from 'lucide-react';
import type { Geometry, Polygon, Point, LineString, MultiLineString } from 'geojson';
import { useViewer } from '@/context/ViewerContext';
import { validateGeometryWithinParent } from '@/utils/geometryValidation';
import { calculatePolygonAreaHectares } from '@/utils/geo';
import { logger } from '@/utils/logger';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

// NOTE: CesiumMap import removed - all geometry types now use global viewer via startDrawing

interface ParentGeometry {
  id: string;
  name: string;
  geometry: Polygon;
}

interface GeometryEditorProps {
  geometryType: 'Point' | 'Polygon' | 'LineString' | 'MultiLineString';
  parentGeometry?: ParentGeometry | null;
  /** Outline drawn for context only; unlike parentGeometry it is never used for containment validation. */
  outlineGeometry?: ParentGeometry | null;
  initialGeometry?: Geometry | null;
  onGeometryChange: (geometry: Geometry | null) => void;
  onValidationChange?: (isValid: boolean, error?: string) => void;
  height?: string;
  disabled?: boolean;
  /** Shown above the drawing tool when the main map is the canvas; receives the way to start drawing on it. */
  mapIntro?: (beginDrawing: () => void) => React.ReactNode;
  /** Another way to get the shape comes first: until there is one, drawing is only this link. */
  drawLink?: string;
}

export const GeometryEditor: React.FC<GeometryEditorProps> = ({
  geometryType,
  parentGeometry,
  outlineGeometry,
  initialGeometry,
  onGeometryChange,
  onValidationChange,
  height = 'h-96',
  disabled = false,
  mapIntro,
  drawLink,
}) => {
  const { t } = useI18n();
  // t is not memoized; keep a ref so callbacks can translate without changing their identity
  const tRef = useRef(t);
  tRef.current = t;
  const { cesiumViewer, startDrawing, mapMode, drawingType } = useViewer(); // Use generic viewer context
  const containerRef = useRef<HTMLDivElement>(null);
  const viewerRef = useRef<any>(null);
  const handlerRef = useRef<any>(null);
  const pointsRef = useRef<any[]>([]);
  const currentEntityRef = useRef<any>(null);
  const parentEntityRef = useRef<any>(null);
  const [isDrawing, setIsDrawing] = useState(false);
  const [currentGeometry, setCurrentGeometry] = useState<Geometry | null>(initialGeometry || null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [area, setArea] = useState<number | null>(null);

  // Initialize Cesium viewer ONLY if no global viewer or explicitly disabled global usage
  // For now, we prefer global viewer if available
  useEffect(() => {
    if (cesiumViewer) return; // Skip local viewer if global exists

    if (!containerRef.current || viewerRef.current || disabled) return;

    const Cesium = window.Cesium;
    if (!Cesium) {
      logger.warn('[GeometryEditor] Cesium not available');
      return;
    }

    const viewer = new Cesium.Viewer(containerRef.current, {
      animation: false,
      timeline: false,
      skyBox: false,
      skyAtmosphere: false,
      homeButton: true,
      navigationHelpButton: false,
      baseLayerPicker: false,
      terrainProvider: new Cesium.EllipsoidTerrainProvider(),
      selectionIndicator: false,
      infoBox: false,
    });

    // Hide credits
    if (viewer.cesiumWidget?.creditContainer) {
      viewer.cesiumWidget.creditContainer.style.display = 'none';
    }

    // Configure scene
    viewer.scene.backgroundColor = Cesium.Color.fromCssColorString('#0f172a');
    viewer.scene.globe.baseColor = Cesium.Color.fromCssColorString('#1f2937');
    viewer.scene.globe.depthTestAgainstTerrain = true;

    // Set up imagery (OSM)
    viewer.imageryLayers.removeAll();
    const osmProvider = new Cesium.UrlTemplateImageryProvider({
      url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
      maximumLevel: 19,
    });
    viewer.imageryLayers.addImageryProvider(osmProvider);

    // Set initial view (Spain)
    viewer.camera.setView({
      destination: Cesium.Cartesian3.fromDegrees(-3.7, 40.41, 600_000),
    });

    viewerRef.current = viewer;

    return () => {
      if (handlerRef.current) {
        handlerRef.current.destroy();
        handlerRef.current = null;
      }
      if (viewerRef.current) {
        viewerRef.current.destroy();
        viewerRef.current = null;
      }
    };
  }, [disabled]);

  // Draw parent geometry if provided
  const drawnOutline = parentGeometry ?? outlineGeometry;
  useEffect(() => {
    if (!viewerRef.current || !drawnOutline) return;

    const Cesium = window.Cesium;
    if (!Cesium) return;

    const viewer = viewerRef.current;
    if (viewer.isDestroyed()) return;

    // Remove previous parent entity
    if (parentEntityRef.current) {
      viewer.entities.remove(parentEntityRef.current);
    }

    // Draw parent polygon
    const coordinates = drawnOutline.geometry.coordinates[0];
    const positions = coordinates.map((coord: number[]) =>
      Cesium.Cartesian3.fromDegrees(coord[0], coord[1])
    );

    parentEntityRef.current = viewer.entities.add({
      id: 'parent-geometry',
      polygon: {
        hierarchy: positions,
        material: Cesium.Color.GRAY.withAlpha(0.2),
        outline: true,
        outlineColor: Cesium.Color.GRAY,
        outlineWidth: 2,
        classificationType: Cesium.ClassificationType.TERRAIN,
      },
      label: {
        text: drawnOutline.name,
        font: '14px sans-serif',
        fillColor: Cesium.Color.GRAY,
        outlineColor: Cesium.Color.WHITE,
        outlineWidth: 2,
        style: Cesium.LabelStyle.FILL_AND_OUTLINE,
        verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
        pixelOffset: new Cesium.Cartesian2(0, -10),
      }
    });

    // Zoom to parent if no current geometry
    if (!currentGeometry) {
      viewer.zoomTo(parentEntityRef.current);
    }
  }, [drawnOutline]); // Removed currentGeometry to prevent re-render loop

  // Follow initialGeometry: redraw when it changes (typed coordinates, map click), clear when null.
  useEffect(() => {
    setCurrentGeometry(initialGeometry || null);

    const viewer = viewerRef.current;
    const Cesium = window.Cesium;
    if (!viewer || !Cesium || viewer.isDestroyed()) return;

    if (initialGeometry) {
      drawGeometry(initialGeometry);
      return;
    }
    if (currentEntityRef.current) {
      viewer.entities.remove(currentEntityRef.current);
      currentEntityRef.current = null;
    }
    pointsRef.current.forEach(point => viewer.entities.remove(point));
    pointsRef.current = [];
  }, [initialGeometry]);

  // Drawing logic
  const drawGeometry = (geometry: Geometry) => {
    if (!viewerRef.current) return;

    const Cesium = window.Cesium;
    if (!Cesium) return;

    const viewer = viewerRef.current;
    if (viewer.isDestroyed()) return;

    // Remove previous geometry
    if (currentEntityRef.current) {
      viewer.entities.remove(currentEntityRef.current);
    }
    pointsRef.current.forEach(point => viewer.entities.remove(point));
    pointsRef.current = [];

    let entity: any = null;

    switch (geometry.type) {
      case 'Point': {
        const point = geometry as Point;
        entity = viewer.entities.add({
          id: 'current-geometry',
          position: Cesium.Cartesian3.fromDegrees(point.coordinates[0], point.coordinates[1]),
          point: {
            pixelSize: 10,
            color: Cesium.Color.YELLOW,
            outlineColor: Cesium.Color.BLACK,
            outlineWidth: 2,
            heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
          }
        });
        break;
      }
      case 'Polygon': {
        const polygon = geometry as Polygon;
        const polyCoords = polygon.coordinates[0];
        const polyPositions = polyCoords.map((coord: number[]) =>
          Cesium.Cartesian3.fromDegrees(coord[0], coord[1])
        );

        // Add point markers
        polyPositions.forEach((pos: any, _index: number) => {
          const pointEntity = viewer.entities.add({
            position: pos,
            point: {
              pixelSize: 8,
              color: Cesium.Color.CYAN,
              outlineColor: Cesium.Color.WHITE,
              outlineWidth: 2,
            }
          });
          pointsRef.current.push(pointEntity);
        });

        entity = viewer.entities.add({
          id: 'current-geometry',
          polygon: {
            hierarchy: polyPositions,
            material: validationError
              ? Cesium.Color.RED.withAlpha(0.3)
              : Cesium.Color.GREEN.withAlpha(0.3),
            outline: true,
            outlineColor: validationError ? Cesium.Color.RED : Cesium.Color.GREEN,
            outlineWidth: 3,
            classificationType: Cesium.ClassificationType.TERRAIN,
          }
        });

        // Calculate area
        const areaHectares = calculatePolygonAreaHectares(polygon);
        setArea(areaHectares);
        break;
      }
      case 'LineString': {
        const lineString = geometry as LineString;
        const linePositions = lineString.coordinates.map((coord: number[]) =>
          Cesium.Cartesian3.fromDegrees(coord[0], coord[1])
        );

        // Add point markers
        linePositions.forEach((pos: any) => {
          const pointEntity = viewer.entities.add({
            position: pos,
            point: {
              pixelSize: 8,
              color: Cesium.Color.CYAN,
              outlineColor: Cesium.Color.WHITE,
              outlineWidth: 2,
            }
          });
          pointsRef.current.push(pointEntity);
        });

        entity = viewer.entities.add({
          id: 'current-geometry',
          polyline: {
            positions: linePositions,
            width: 3,
            material: validationError
              ? Cesium.Color.RED
              : Cesium.Color.GREEN,
            clampToGround: true,
          }
        });
        break;
      }
      case 'MultiLineString': {
        const multiLine = geometry as MultiLineString;
        multiLine.coordinates.forEach((lineCoords: number[][], lineIndex: number) => {
          const linePositions = lineCoords.map((coord: number[]) =>
            Cesium.Cartesian3.fromDegrees(coord[0], coord[1])
          );

          // Add point markers
          linePositions.forEach((pos: any) => {
            const pointEntity = viewer.entities.add({
              position: pos,
              point: {
                pixelSize: 8,
                color: Cesium.Color.CYAN,
                outlineColor: Cesium.Color.WHITE,
                outlineWidth: 2,
              }
            });
            pointsRef.current.push(pointEntity);
          });

          const lineEntity = viewer.entities.add({
            polyline: {
              positions: linePositions,
              width: 3,
              material: validationError
                ? Cesium.Color.RED
                : Cesium.Color.GREEN,
              clampToGround: true,
            }
          });

          if (lineIndex === 0) {
            entity = lineEntity; // Use first line as main entity for zoom
          }
        });
        break;
      }
    }

    if (entity) {
      currentEntityRef.current = entity;
      viewer.zoomTo(entity);
    }
  };

  // NOTE: Removed embedded CesiumMap for Point mode.
  // ALL geometry types now use the global viewer via startDrawing for unified UX.

  // Validate geometry against parent
  const validateGeometry = useCallback((geometry: Geometry) => {
    if (!parentGeometry || !geometry) {
      setValidationError(null);
      onValidationChange?.(true);
      return;
    }

    const validation = validateGeometryWithinParent(geometry, parentGeometry.geometry);

    if (!validation.valid) {
      setValidationError(validation.error || tRef.current('wizard.geometry_editor.invalid_geometry'));
      onValidationChange?.(false, validation.error);

      // Update entity color to red
      if (currentEntityRef.current && viewerRef.current) {
        const Cesium = window.Cesium;
        if (geometry.type === 'Polygon') {
          currentEntityRef.current.polygon.material = Cesium.Color.RED.withAlpha(0.3);
          currentEntityRef.current.polygon.outlineColor = Cesium.Color.RED;
        } else if (geometry.type === 'LineString' || geometry.type === 'MultiLineString') {
          currentEntityRef.current.polyline.material = Cesium.Color.RED;
        }
      }
    } else {
      setValidationError(null);
      onValidationChange?.(true);

      // Update entity color to green
      if (currentEntityRef.current && viewerRef.current) {
        const Cesium = window.Cesium;
        if (geometry.type === 'Polygon') {
          currentEntityRef.current.polygon.material = Cesium.Color.GREEN.withAlpha(0.3);
          currentEntityRef.current.polygon.outlineColor = Cesium.Color.GREEN;
        } else if (geometry.type === 'LineString' || geometry.type === 'MultiLineString') {
          currentEntityRef.current.polyline.material = Cesium.Color.GREEN;
        }
      }
    }
  }, [parentGeometry, onValidationChange]);

  // Setup drawing handler for Polygon/LineString/MultiLineString
  useEffect(() => {
    if (!viewerRef.current || disabled) {
      return;
    }

    const Cesium = window.Cesium;
    if (!Cesium) return;

    const viewer = viewerRef.current;
    if (viewer.isDestroyed()) return;

    const handler = new Cesium.ScreenSpaceEventHandler(viewer.scene.canvas);
    handlerRef.current = handler;

    const positions: any[] = [];
    let isDrawing = false;

    const startDrawing = () => {
      if (disabled) return;
      positions.length = 0;
      isDrawing = true;
      setIsDrawing(true);

      // Clear previous geometry
      if (currentEntityRef.current) {
        viewer.entities.remove(currentEntityRef.current);
      }
      pointsRef.current.forEach(point => viewer.entities.remove(point));
      pointsRef.current = [];
    };

    const finishDrawing = (finalPositions: any[]) => {
      if (finalPositions.length < (geometryType === 'Polygon' ? 3 : 2)) return;

      // Convert to GeoJSON
      const coordinates = finalPositions.map(pos => {
        const cartographic = Cesium.Cartographic.fromCartesian(pos);
        return [
          Cesium.Math.toDegrees(cartographic.longitude),
          Cesium.Math.toDegrees(cartographic.latitude)
        ];
      });

      let geometry: Geometry;

      if (geometryType === 'Polygon') {
        // Close polygon
        coordinates.push(coordinates[0]);
        geometry = {
          type: 'Polygon',
          coordinates: [coordinates]
        };
      } else if (geometryType === 'LineString') {
        geometry = {
          type: 'LineString',
          coordinates: coordinates
        };
      } else {
        // MultiLineString - for now, single line
        geometry = {
          type: 'MultiLineString',
          coordinates: [coordinates]
        };
      }

      setCurrentGeometry(geometry);
      onGeometryChange(geometry);
      validateGeometry(geometry);
      isDrawing = false;
      setIsDrawing(false);
    };

    handler.setInputAction((click: any) => {
      if (disabled) return;

      const cartesian = viewer.camera.pickEllipsoid(click.position, viewer.scene.globe.ellipsoid);
      if (!cartesian) return;

      const cartographic = Cesium.Cartographic.fromCartesian(cartesian);
      const lon = Cesium.Math.toDegrees(cartographic.longitude);
      const lat = Cesium.Math.toDegrees(cartographic.latitude);

      if (!isDrawing) {
        startDrawing();
      }

      positions.push(Cesium.Cartesian3.fromDegrees(lon, lat));

      // Add point marker
      const pointEntity = viewer.entities.add({
        position: positions[positions.length - 1],
        point: {
          pixelSize: 8,
          color: Cesium.Color.CYAN,
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: 2,
        }
      });
      pointsRef.current.push(pointEntity);

      // Update preview
      if (geometryType === 'Polygon' && positions.length >= 3) {
        // Draw polygon preview
        if (currentEntityRef.current) {
          viewer.entities.remove(currentEntityRef.current);
        }

        currentEntityRef.current = viewer.entities.add({
          polygon: {
            hierarchy: positions,
            material: Cesium.Color.YELLOW.withAlpha(0.3),
            outline: true,
            outlineColor: Cesium.Color.YELLOW,
            outlineWidth: 2,
            classificationType: Cesium.ClassificationType.TERRAIN,
          }
        });
      } else if ((geometryType === 'LineString' || geometryType === 'MultiLineString') && positions.length >= 2) {
        // Draw line preview
        if (currentEntityRef.current) {
          viewer.entities.remove(currentEntityRef.current);
        }

        currentEntityRef.current = viewer.entities.add({
          polyline: {
            positions: positions,
            width: 3,
            material: Cesium.Color.YELLOW,
            clampToGround: true,
          }
        });
      }
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK);

    // Double-click to finish polygon
    if (geometryType === 'Polygon') {
      handler.setInputAction(() => {
        if (positions.length >= 3) {
          finishDrawing(positions);
        }
      }, Cesium.ScreenSpaceEventType.LEFT_DOUBLE_CLICK);
    }

    // Right-click to finish line
    if (geometryType === 'LineString' || geometryType === 'MultiLineString') {
      handler.setInputAction(() => {
        if (positions.length >= 2) {
          finishDrawing(positions);
        }
      }, Cesium.ScreenSpaceEventType.RIGHT_CLICK);
    }

    return () => {
      handler.destroy();
      handlerRef.current = null;
    };
  }, [geometryType, disabled, parentGeometry, validateGeometry]);

  // Re-validate when parent changes
  useEffect(() => {
    if (currentGeometry && parentGeometry) {
      validateGeometry(currentGeometry);
    }
  }, [parentGeometry, currentGeometry, validateGeometry]);

  const handleClear = () => {
    if (!viewerRef.current) return;

    const viewer = viewerRef.current;
    if (currentEntityRef.current) {
      viewer.entities.remove(currentEntityRef.current);
      currentEntityRef.current = null;
    }
    pointsRef.current.forEach(point => viewer.entities.remove(point));
    pointsRef.current = [];

    setCurrentGeometry(null);
    setValidationError(null);
    setArea(null);
    onGeometryChange(null);
    onValidationChange?.(true);
    setIsDrawing(false);
  };

  const handleUndo = () => {
    if (!viewerRef.current || pointsRef.current.length === 0) return;

    const Cesium = window.Cesium;
    if (!Cesium) return;

    const viewer = viewerRef.current;
    const lastPoint = pointsRef.current.pop();
    if (lastPoint) {
      viewer.entities.remove(lastPoint);
    }

    // Rebuild geometry without last point
    if (pointsRef.current.length > 0) {
      const positions = pointsRef.current.map((point: any) => point.position._value);

      if (currentEntityRef.current) {
        viewer.entities.remove(currentEntityRef.current);
      }

      if (geometryType === 'Polygon' && positions.length >= 3) {
        currentEntityRef.current = viewer.entities.add({
          polygon: {
            hierarchy: positions,
            material: Cesium.Color.YELLOW.withAlpha(0.3),
            outline: true,
            outlineColor: Cesium.Color.YELLOW,
            outlineWidth: 2,
          }
        });
      } else if ((geometryType === 'LineString' || geometryType === 'MultiLineString') && positions.length >= 2) {
        currentEntityRef.current = viewer.entities.add({
          polyline: {
            positions: positions,
            width: 3,
            material: Cesium.Color.YELLOW,
            clampToGround: true,
          }
        });
      }
    } else {
      if (currentEntityRef.current) {
        viewer.entities.remove(currentEntityRef.current);
        currentEntityRef.current = null;
      }
      setCurrentGeometry(null);
      onGeometryChange(null);
    }
  };

  const getInstructions = (): string => {
    // Instructions for all geometry types
    switch (geometryType) {
      case 'Point':
        return t('wizard.geometry_editor.instr_point');
      case 'Polygon':
        return t('wizard.geometry_editor.instr_polygon');
      case 'LineString':
        return t('wizard.geometry_editor.instr_line');
      case 'MultiLineString':
        return t('wizard.geometry_editor.instr_multiline');
      default:
        return '';
    }
  };

  // Hands the main map over for drawing: the wizard steps aside until the shape is closed.
  const beginDrawing = () => {
    // Already drawing this shape: starting again would throw away the corners marked so far.
    if (mapMode === 'DRAW_GEOMETRY' && drawingType === geometryType) return;
    startDrawing(geometryType, (geom) => {
      setCurrentGeometry(geom);
      onGeometryChange(geom);
      // Calculate area if polygon
      if (geom.type === 'Polygon') {
        setArea(calculatePolygonAreaHectares(geom as Polygon));
      }
      // Validate
      if (parentGeometry) {
        const val = validateGeometryWithinParent(geom, parentGeometry.geometry);
        setValidationError(val.valid ? null : val.error || t('wizard.geometry_editor.invalid'));
        onValidationChange?.(val.valid, val.error);
      } else {
        setValidationError(null);
        onValidationChange?.(true);
      }
    });
  };

  return (
    <div className="space-y-3">
      {cesiumViewer && !currentGeometry && mapIntro?.(beginDrawing)}
      {cesiumViewer && !currentGeometry && drawLink ? (
        <Button type="button" variant="ghost" size="md" onClick={beginDrawing} leadingIcon={<PenTool className="w-4 h-4" />}>
          {drawLink}
        </Button>
      ) : (
      <div className={`${height} rounded-lg overflow-hidden border border-nkz-border bg-nkz-bg-secondary relative`}>
        {cesiumViewer ? (
          // Global Viewer Mode UI
          <div className="w-full h-full flex flex-col items-center justify-center bg-nkz-surface-sunken p-6 text-center">
            <div className="mb-4">
              <div className="w-16 h-16 bg-nkz-info-soft rounded-full flex items-center justify-center mx-auto mb-3">
                {geometryType === 'Point' ? (
                  <MapPin className="w-8 h-8 text-nkz-info" />
                ) : (
                  <PenTool className="w-8 h-8 text-nkz-info" />
                )}
              </div>
              <h3 className="text-lg font-semibold text-nkz-text-primary">
                {geometryType === 'Point' ? t('wizard.geometry_editor.select_location') : t('wizard.geometry_editor.interactive_mode')}
              </h3>
              <p className="text-nkz-muted max-w-sm mx-auto mt-1">
                {geometryType === 'Point'
                  ? t('wizard.geometry_editor.point_hint')
                  : t('wizard.geometry_editor.draw_hint', { type: geometryType })}
              </p>
            </div>

            <div className="flex gap-3">
              <Button
                variant="primary"
                onClick={beginDrawing}
                className="flex items-center gap-2 px-5 py-2.5 rounded-lg font-medium transition shadow-sm"
              >
                {geometryType === 'Point' ? (
                  <>
                    <MapPin className="w-4 h-4" />
                    {currentGeometry ? t('wizard.geometry_editor.change_location') : t('wizard.geometry_editor.select_on_map')}
                  </>
                ) : (
                  <>
                    <PenTool className="w-4 h-4" />
                    {currentGeometry ? t('wizard.geometry_editor.redraw') : t('wizard.geometry_editor.start_drawing')}
                  </>
                )}
              </Button>

              {currentGeometry && (
                <Button variant="ghost"
                  onClick={() => {
                    setCurrentGeometry(null);
                    onGeometryChange(null);
                    setArea(null);
                    setValidationError(null);
                  }}
                  className="flex items-center gap-2 px-5 py-2.5 bg-nkz-surface text-nkz-text-primary border border-nkz-border rounded-lg hover:bg-nkz-bg-secondary font-medium transition shadow-sm"
                >
                  <Eraser className="w-4 h-4" />
                  {t('wizard.geometry_editor.clear')}
                </Button>
              )}
            </div>

            {currentGeometry && (
              <div className="mt-6 bg-nkz-surface p-4 rounded-lg shadow-sm border border-nkz-border text-left w-full max-w-md">
                <div className="flex items-center justify-between mb-2">
                  <span className="text-sm font-semibold text-nkz-text-primary">{t('wizard.geometry_editor.selected_geometry')}</span>
                  {validationError ? (
                    <span className="text-xs text-nkz-danger-strong flex items-center gap-1 font-medium">
                      <AlertCircle className="w-3 h-3" /> {validationError}
                    </span>
                  ) : (
                    <span className="text-xs text-nkz-success-strong flex items-center gap-1 font-medium">
                      <CheckCircle2 className="w-3 h-3" /> {t('wizard.geometry_editor.valid')}
                    </span>
                  )}
                </div>
                <div className="text-xs text-mono bg-nkz-bg-secondary p-2 rounded border border-nkz-border overflow-hidden text-ellipsis whitespace-nowrap">
                  {currentGeometry.type === 'Point' ? (
                    <>
                      📍 {t('wizard.geometry_editor.coordinates', { lat: (currentGeometry as Point).coordinates[1].toFixed(6), lon: (currentGeometry as Point).coordinates[0].toFixed(6) })}
                    </>
                  ) : (
                    <>
                      {t('wizard.geometry_editor.type_label', { type: currentGeometry.type })} •
                      {' '}{area ? t('wizard.geometry_editor.area_ha', { value: area.toFixed(2) }) : t('wizard.geometry_editor.coordinates_captured')}
                    </>
                  )}
                </div>
              </div>
            )}
          </div>
        ) : (
          // Local Viewer Mode (Fallback)
          <div ref={containerRef} className="w-full h-full" />
        )}

        {/* Instructions overlay */}
        {!currentGeometry && !isDrawing && (
          <div className="absolute top-4 left-4 bg-nkz-surface/90 px-3 py-2 rounded shadow text-sm z-10 max-w-xs">
            <p className="font-medium text-nkz-text-primary">{getInstructions()}</p>
          </div>
        )}

        {/* Status overlay */}
        {currentGeometry && (
          <div className="absolute bottom-4 left-4 bg-nkz-surface/90 px-3 py-2 rounded shadow text-sm z-10">
            {validationError ? (
              <div className="flex items-center gap-2 text-nkz-danger-strong">
                <AlertCircle className="w-4 h-4" />
                <span>{validationError}</span>
              </div>
            ) : (
              <div className="flex items-center gap-2 text-nkz-success-strong">
                <CheckCircle2 className="w-4 h-4" />
                <span>{t('wizard.geometry_editor.geometry_valid')}</span>
              </div>
            )}
            {area !== null && (
              <div className="text-xs text-nkz-text-secondary mt-1">
                {t('wizard.geometry_editor.area_ha', { value: area.toFixed(2) })}
              </div>
            )}
          </div>
        )}

        {/* Tools */}
        <div className="absolute top-4 right-4 flex gap-2 z-10">
          {isDrawing && (
            <Button variant="ghost"
              type="button"
              onClick={handleUndo}
              disabled={disabled || pointsRef.current.length === 0}
              className="px-3 py-2 bg-nkz-surface rounded shadow hover:bg-nkz-bg-secondary transition disabled:opacity-50"
              title={t('wizard.geometry_editor.undo_last_point')}
            >
              <RotateCcw className="w-4 h-4" />
            </Button>
          )}
          {currentGeometry && (
            <Button variant="ghost"
              type="button"
              onClick={handleClear}
              disabled={disabled}
              className="px-3 py-2 bg-nkz-surface rounded shadow hover:bg-nkz-bg-secondary transition disabled:opacity-50"
              title={t('wizard.geometry_editor.clear_geometry')}
            >
              <Eraser className="w-4 h-4" />
            </Button>
          )}
        </div>
      </div>
      )}

      {parentGeometry && (
        <div className="text-xs text-nkz-warning-strong bg-nkz-warning-soft border border-nkz-warning/30 rounded px-3 py-2">
          <strong>{t('wizard.summary.parent')}</strong> {t('wizard.geometry_editor.parent_shown', { name: parentGeometry.name })}
        </div>
      )}
    </div>
  );
};
