import { useEffect } from 'react';
import { logger } from '@/utils/logger';

/**
 * Handles entity click selection in view mode.
 * Extracted from CesiumMap.tsx entity selection useEffect.
 */
export function useEntitySelection(
  viewerRef: React.MutableRefObject<any>,
  mode: 'view' | 'picker',
  onEntitySelect?: (entity: { id: string; type: string }) => void
) {
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || mode !== 'view' || !onEntitySelect) return;

    const Cesium = window.Cesium;
    if (!Cesium) return;

    const handler = new Cesium.ScreenSpaceEventHandler(viewer.scene.canvas);
    handler.setInputAction((click: any) => {
      const pickedObject = viewer.scene.pick(click.position);
      if (Cesium.defined(pickedObject) && pickedObject.id) {
        const entity = pickedObject.id;
        // Entities of a module's own data source (map-layer slots) are not
        // platform entities: the module handles their clicks itself.
        if (entity.entityCollection !== viewer.entities) return;
        const entityId: string = entity.id;

        logger.log('[CesiumMap] Clicked entity:', entityId);
        // The broker's type, when the map draws several types in one layer.
        const drawnType: string | undefined = entity.properties?.entityType?.getValue();

        if (entityId.startsWith('sensor-')) {
          onEntitySelect({ id: entityId.replace('sensor-', ''), type: drawnType ?? 'AgriSensor' });
        } else if (entityId.startsWith('parcel-')) {
          onEntitySelect({ id: entityId.replace('parcel-', ''), type: 'AgriParcel' });
        } else if (entityId.startsWith('robot-')) {
          onEntitySelect({ id: entityId.replace('robot-', ''), type: drawnType ?? 'AutonomousMobileRobot' });
        } else if (entityId.startsWith('machine-')) {
          onEntitySelect({ id: entityId.replace('machine-', ''), type: 'ManufacturingMachine' });
        } else if (entityId.startsWith('fieldphoto-')) {
          onEntitySelect({ id: entityId.replace('fieldphoto-', ''), type: 'AgriParcelRecord' });
        } else {
          onEntitySelect({ id: entityId, type: 'Unknown' });
        }
      }
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK);

    return () => {
      if (!viewer.isDestroyed()) {
        handler.destroy();
      }
    };
  }, [mode, onEntitySelect]);
}
