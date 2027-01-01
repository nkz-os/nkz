import type { placementReducer } from '@/machines/placementMachine';
import { toPlantItems } from './submission/plants';
import { validateIoTConfig, validateDataloggerStep, validateGeometryStep } from './iotValidation';
import { missingSdmFields, LOCATION_REQUIRED } from './sdmFields';
import type { GeoAssetFormData, IoTSensorFormData, FleetFormData, StepId } from './types';
import { validateGeometryWithinParent } from '@/utils/geometryValidation';

/** i18n key of what keeps the wizard on a step, or null when it may go on. */
export function validateStep(
  stepId: StepId,
  entityType: string | null,
  formData: GeoAssetFormData | IoTSensorFormData | FleetFormData | null,
  placementState: ReturnType<typeof placementReducer>,
  canInstall: boolean,
): string | null {
  switch (stepId) {
    case 'type':
      return entityType ? null : 'wizard.validation.type_required';

    case 'geo-config':
      // Individual plants have no name: they need their parcel instead
      if (entityType === 'AgriPlant') {
        const parent = (formData as GeoAssetFormData | null)?.parentEntity;
        return parent?.type === 'AgriParcel' ? null : 'wizard.plants.parcel_required';
      }
      if (!formData?.name.trim()) return 'wizard.validation.name_required';
      return missingSdmFields(entityType ?? '', (formData as GeoAssetFormData).additionalAttributes).length
        ? 'wizard.validation.sdm_required' : null;
    case 'fleet-config':
      return formData?.name.trim() ? null : 'wizard.validation.name_required';

    case 'iot-config': {
      if (!formData?.name.trim()) return 'wizard.validation.name_required';
      const iotData = formData as IoTSensorFormData;
      return validateIoTConfig(entityType, iotData);
    }

    case 'datalogger':
      return validateDataloggerStep(entityType, formData as IoTSensorFormData, canInstall);

    case 'geometry':
      // A parcel is its outline, whatever placement mode is selected.
      if (entityType === 'AgriParcel') {
        const missing = validateGeometryStep(entityType, formData?.geometry);
        if (missing) return missing;
        // The parent can be chosen after the outline is drawn: checked here, whatever the order.
        const asset = formData as GeoAssetFormData;
        if (asset.isSubdivision && asset.parentEntity?.geometry && asset.geometry
          && !validateGeometryWithinParent(asset.geometry, asset.parentEntity.geometry).valid) {
          return 'wizard.geometry.outside_parent';
        }
        return null;
      }
      if (placementState.mode === 'stamp') {
        return placementState.stampedInstances.length > 0 ? null : 'wizard.validation.stamp_required';
      }
      if (placementState.mode === 'array') {
        return placementState.stampedInstances.length > 0 ? null : 'wizard.validation.array_required';
      }
      if (placementState.mode === 'line') {
        return placementState.stampedInstances.length > 0 ? null : 'wizard.line.required';
      }
      if (entityType === 'AgriPlant') {
        // single/multi: a point is required (polygons and lines are not plants)
        return toPlantItems(placementState, formData as GeoAssetFormData).length > 0
          ? null : 'wizard.plants.points_required';
      }
      if (LOCATION_REQUIRED.has(entityType ?? '') && !formData?.geometry) {
        return 'wizard.validation.location_required';
      }
      // Point geometry is optional except for a Device (fixed sensor)
      return validateGeometryStep(entityType, formData?.geometry);

    default:
      return null;
  }
}
