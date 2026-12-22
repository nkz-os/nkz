/**
 * EntityWizard 3.0 — modular per-category wizard
 *
 * Architecture:
 *   - WizardProvider holds all form state (typed discriminated union)
 *   - placementState lives here as local useReducer (UI state, not form payload)
 *   - Steps are routed by macroCategory; step count varies per flow
 *   - Submission is delegated to pure handlers in submission/
 */

import { useReducer, useState, useEffect, useCallback } from 'react';
import {
  X, ArrowRight, ArrowLeft, Check, Loader2,
  Search, Settings, Radio, Tractor, MapPin, Palette, FileText, Database,
} from 'lucide-react';
import { useViewer } from '@/context/ViewerContext';
import { placementReducer, INITIAL_STATE } from '@/machines/placementMachine';
import { WizardProvider, useWizard } from './WizardContext';
import { StepTypeSelection } from './steps/StepTypeSelection';
import { StepGeoAssetConfig } from './steps/StepGeoAssetConfig';
import { StepIoTSensorConfig } from './steps/StepIoTSensorConfig';
import { StepDatalogger } from './steps/StepDatalogger';
import { StepFleetConfig } from './steps/StepFleetConfig';
import { StepGeometry } from './steps/StepGeometry';
import { StepVisualization } from './steps/StepVisualization';
import { StepSummary } from './steps/StepSummary';
import { RobotCredentialsModal, type RobotCredentials } from './RobotCredentialsModal';
import { MqttCredentialsModal, type MqttCredentials } from './MqttCredentialsModal';
import { DataloggerCredentialsModal } from './DataloggerCredentialsModal';
import { DataloggerRotationNotice } from './DataloggerRotationNotice';
import { apiErrorMessage, DATALOGGER_INSTALLER_ROLES } from '@/services/dataloggersApi';
import { useAuth } from '@/context/KeycloakAuthContext';
import { submitGeoAsset } from './submission/submitGeoAsset';
import { submitPlants, toPlantItems } from './submission/plants';
import { validateIoTConfig, validateDataloggerStep, validateGeometryStep } from './iotValidation';
import { missingSdmFields, LOCATION_REQUIRED } from './sdmFields';
import { submitIoTSensor, type NewDataloggerResult } from './submission/submitIoTSensor';
import { submitFleet } from './submission/submitFleet';
import type { EntityWizardProps, GeoAssetFormData, IoTSensorFormData, FleetFormData } from './types';
import type { StepId } from './types';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

// ─── Step icon map ───────────────────────────────────────────────────────────

const STEP_ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  type: Search,
  'geo-config': Settings,
  'iot-config': Radio,
  datalogger: Database,
  'fleet-config': Tractor,
  geometry: MapPin,
  visualization: Palette,
  summary: FileText,
};

// ─── Step router ──────────────────────────────────────────────────────────────

/* eslint-disable @typescript-eslint/no-explicit-any */
interface StepRouterProps {
  stepId: StepId;
  placementState: ReturnType<typeof placementReducer>;
  dispatchPlacement: React.Dispatch<Parameters<typeof placementReducer>[1]>;
  /** Plants imported from a file in the data step: the wizard is done. */
  onPlantsImported?: () => void;
}

function StepRouter({ stepId, placementState, dispatchPlacement, onPlantsImported }: StepRouterProps) {
  switch (stepId) {
    case 'type':        return <StepTypeSelection />;
    case 'geo-config':  return <StepGeoAssetConfig onPlantsImported={onPlantsImported} />;
    case 'iot-config':  return <StepIoTSensorConfig />;
    case 'datalogger':  return <StepDatalogger />;
    case 'fleet-config': return <StepFleetConfig />;
    case 'geometry':    return <StepGeometry placementState={placementState} dispatchPlacement={dispatchPlacement} />;
    case 'visualization': return <StepVisualization />;
    case 'summary':     return <StepSummary placementState={placementState} />;
    default:            return null;
  }
}

// ─── Stepper indicator with icons ────────────────────────────────────────────

function StepperIndicator() {
  const { steps, stepIndex } = useWizard();
  const { t } = useI18n();
  return (
    <div className="flex items-center gap-0 mt-2">
      {steps.map((s, i) => {
        const Icon = STEP_ICONS[s.id] ?? Search;
        const isActive = i === stepIndex;
        const isDone = i < stepIndex;
        return (
          <div key={s.id} className="flex items-center">
            {/* Step dot + icon */}
            <div className="flex flex-col items-center">
              <div
                className={`flex items-center justify-center w-8 h-8 rounded-full transition-all duration-300 ${
                  isDone
                    ? 'bg-nkz-accent-base text-nkz-text-on-accent shadow-sm'
                    : isActive
                      ? 'bg-nkz-accent-soft text-nkz-accent-strong ring-2 ring-nkz-accent-base/30'
                      : 'bg-nkz-surface-sunken text-nkz-text-muted'
                }`}
              >
                {isDone ? (
                  <Check className="w-4 h-4" />
                ) : (
                  <Icon className="w-4 h-4" />
                )}
              </div>
              <span
                className={`text-[10px] mt-1 whitespace-nowrap transition-colors ${
                  isActive
                    ? 'font-semibold text-nkz-accent-strong'
                    : isDone
                      ? 'text-nkz-text-secondary'
                      : 'text-nkz-text-muted'
                }`}
              >
                {t(s.label)}
              </span>
            </div>
            {/* Connector line */}
            {i < steps.length - 1 && (
              <div
                className={`w-8 h-px mx-1 self-start mt-4 transition-colors ${
                  i < stepIndex ? 'bg-nkz-accent-base' : 'bg-nkz-surface-sunken'
                }`}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}

// ─── Validate current step before advancing ───────────────────────────────────
// Returns an i18n key, translated by the caller.

function validateStep(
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

// ─── Inner wizard (inside WizardProvider) ─────────────────────────────────────

interface InnerWizardProps {
  onClose: () => void;
  onSuccess?: () => void;
}

function InnerWizard({ onClose, onSuccess }: InnerWizardProps) {
  const {
    entityType, formData, currentStep, updateFormData,
    isFirstStep, isLastStep, goNext, goBack,
    loading, error, validationError,
    setLoading, setError, reset,
  } = useWizard();
  const { t } = useI18n();
  const canInstall = useAuth().hasAnyRole(DATALOGGER_INSTALLER_ROLES);

  const { mapMode } = useViewer();
  const [placementState, dispatchPlacement] = useReducer(placementReducer, INITIAL_STATE);
  const [robotCredentials, setRobotCredentials] = useState<RobotCredentials | null>(null);
  const [mqttCredentials, setMqttCredentials] = useState<MqttCredentials | null>(null);
  // One-time datalogger account: held only while its modal is open, dropped on close.
  const [newDatalogger, setNewDatalogger] = useState<NewDataloggerResult | null>(null);
  // The sensor is registered on a datalogger whose broker account must be re-issued.
  const [needsRotation, setNeedsRotation] = useState(false);

  // Side panel mode: when interacting with the map (picking, drawing, stamping)
  // OR when on geometry step with array/stamp placement (always needs map access)
  const isGeometryWithPlacement = currentStep.id === 'geometry'
    && (placementState.mode === 'array' || placementState.mode === 'stamp' || placementState.mode === 'line');
  const isMapInteractMode = isGeometryWithPlacement
    || (mapMode as string) === 'STAMP_INSTANCES'
    || (mapMode as string) === 'PREVIEW_MODEL'
    || (mapMode as string) === 'DRAW_GEOMETRY'
    || (mapMode as string) === 'PICK_LOCATION';

  // Reset placement state when wizard resets, and when the type changes (a mode such as
  // 'line' only exists for some types and must not carry over to another one)
  useEffect(() => {
    dispatchPlacement({ type: 'RESET' });
  }, [entityType]);

  // useCallback MUST be called before any conditional return (React hooks rule)
  const handleClose = useCallback(() => {
    reset();
    dispatchPlacement({ type: 'RESET' });
    onClose();
  }, [reset, onClose]);

  const handleNext = () => {
    const err = validateStep(currentStep.id, entityType, formData as any, placementState, canInstall);
    if (err) { setError(t(err)); return; }
    goNext();
  };

  const handleSubmit = async () => {
    setLoading(true);
    setError(null);
    try {
      if (!entityType || !formData) throw new Error(t('wizard.errors.incomplete_state'));

      switch (formData.macroCategory) {
        case 'assets': {
          if (entityType === 'AgriPlant') {
            // One AgriPlant per placed point, written by entity-manager (ids server-side)
            const res = await submitPlants(placementState, formData as GeoAssetFormData);
            if (onSuccess) onSuccess();
            if (res.rejected?.length) {
              // some were left out: say so instead of closing as if all were written
              setError(t('wizard.plants.partial', { written: res.written.length, rejected: res.rejected.length }));
              break;
            }
            onClose();
            break;
          }
          await submitGeoAsset(entityType, formData as GeoAssetFormData, placementState);
          if (onSuccess) onSuccess();
          onClose();
          break;
        }
        case 'sensors': {
          const result = await submitIoTSensor(entityType, formData as IoTSensorFormData);
          if (result.newDatalogger) {
            setNewDatalogger(result.newDatalogger);
            // Don't close — wait for user to save the datalogger credentials
          } else if (result.needsRotation) {
            setNeedsRotation(true);
            // Don't close — the user must know the sensor cannot publish yet
          } else if (result.mqttCredentials) {
            setMqttCredentials(result.mqttCredentials);
            // Don't close — wait for user to save credentials
          } else {
            if (onSuccess) onSuccess();
            onClose();
          }
          break;
        }
        case 'fleet': {
          const result = await submitFleet(entityType, formData as FleetFormData);
          if (result.robotCredentials) {
            setRobotCredentials(result.robotCredentials);
            if (onSuccess) onSuccess();
            // Don't close — wait for user to save credentials
          } else {
            if (onSuccess) onSuccess();
            onClose();
          }
          break;
        }
      }
    } catch (err: any) {
      let msg = apiErrorMessage(err, t('wizard.errors.create_failed'));
      if (err.createdDataloggerId) {
        // The datalogger exists now: retry on it instead of creating a second one.
        // Its password was never kept; it can be regenerated in Settings.
        updateFormData({ dataloggerMode: 'existing', dataloggerId: err.createdDataloggerId });
        msg = `${msg} ${t('wizard.datalogger.created_retry')}`;
      }
      setError(msg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <div className={`fixed inset-0 z-50 flex items-start justify-center pt-10 ${
        isMapInteractMode
          ? 'pointer-events-none'
          : 'bg-black bg-opacity-50'
      }`}>
        <div className={`bg-nkz-surface text-nkz-text-primary shadow-xl flex flex-col transition-all duration-300 ${
          isMapInteractMode
            ? 'absolute top-20 right-4 w-96 max-h-[80vh] pointer-events-auto rounded-xl border border-nkz-border'
            : 'rounded-2xl max-w-5xl w-full max-h-[85vh] mx-4'
        }`}>
          {/* Header */}
          <div className="bg-nkz-surface px-8 pt-6 pb-4 border-b border-nkz-border flex justify-between items-start sticky top-0 z-10 rounded-t-2xl">
            <div>
              <h2 className="text-xl font-bold text-nkz-text-primary">{t('wizard.title')}</h2>
              <StepperIndicator />
            </div>
            <Button
              onClick={handleClose}
              variant="ghost"
              size="sm"
              className="text-nkz-text-muted hover:text-nkz-text-primary -mt-1"
            >
              <X className="w-5 h-5" />
            </Button>
          </div>

          {/* Content */}
          <div className="p-8 flex-1 overflow-y-auto">
            {(error || validationError) && (
              <div className="mb-6 bg-nkz-danger-soft border border-nkz-danger/20 text-nkz-danger-strong px-4 py-3 rounded-lg text-sm">
                {error ?? validationError}
              </div>
            )}
            <StepRouter
              stepId={currentStep.id}
              placementState={placementState}
              dispatchPlacement={dispatchPlacement}
              onPlantsImported={() => { if (onSuccess) onSuccess(); onClose(); }}
            />
          </div>

          {/* Footer */}
          <div className="bg-nkz-bg-secondary px-8 py-4 border-t border-nkz-border flex justify-between items-center rounded-b-2xl">
            <Button
              variant="ghost"
              size="md"
              onClick={goBack}
              disabled={isFirstStep || loading}
              leadingIcon={<ArrowLeft className="w-4 h-4" />}
            >
              {t('wizard.back')}
            </Button>

            {isLastStep ? (
              <Button
                variant="primary"
                size="md"
                onClick={handleSubmit}
                disabled={loading}
                trailingIcon={loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Check className="w-4 h-4" />}
              >
                {loading ? t('wizard.creating') : t('wizard.create')}
              </Button>
            ) : (
              <Button
                variant="primary"
                size="md"
                onClick={handleNext}
                disabled={loading}
                trailingIcon={<ArrowRight className="w-4 h-4" />}
              >
                {t('wizard.next')}
              </Button>
            )}
          </div>
        </div>
      </div>

      {/* Loading overlay */}
      {loading && (
        <div className="fixed inset-0 z-[100] bg-black/60 flex items-center justify-center">
          <div className="bg-nkz-surface p-8 rounded-3xl shadow-2xl flex flex-col items-center max-w-sm w-full mx-4">
            <Loader2 className="w-12 h-12 text-nkz-info animate-spin mb-4" />
            <h3 className="text-xl font-bold text-nkz-text-primary">{t('wizard.creating_entity')}</h3>
            <p className="text-nkz-text-muted mt-2 text-sm text-center">{t('wizard.do_not_close')}</p>
          </div>
        </div>
      )}

      {/* Robot credentials */}
      {robotCredentials && (
        <RobotCredentialsModal
          isOpen
          onClose={() => { setRobotCredentials(null); onClose(); }}
          robotName={formData?.name ?? ''}
          credentials={robotCredentials}
        />
      )}

      {/* Datalogger credentials (new datalogger only) */}
      {newDatalogger && (
        <DataloggerCredentialsModal
          isOpen
          onClose={() => {
            setNewDatalogger(null);
            if (onSuccess) onSuccess();
            onClose();
          }}
          datalogger={{ id: newDatalogger.id, name: newDatalogger.name }}
          credentials={newDatalogger.mqtt}
          topic={newDatalogger.topic}
        />
      )}

      {needsRotation && (
        <DataloggerRotationNotice
          onClose={() => {
            setNeedsRotation(false);
            if (onSuccess) onSuccess();
            onClose();
          }}
        />
      )}

      {/* MQTT credentials */}
      {mqttCredentials && (
        <MqttCredentialsModal
          isOpen
          onClose={() => {
            setMqttCredentials(null);
            if (onSuccess) onSuccess();
            onClose();
          }}
          deviceName={formData?.name ?? ''}
          credentials={mqttCredentials}
        />
      )}
    </>
  );
}

// ─── Public export — wraps InnerWizard with the provider ─────────────────────

export const EntityWizard: React.FC<EntityWizardProps> = ({
  isOpen,
  onClose,
  onSuccess,
  initialEntityType,
}) => {
  if (!isOpen) return null;
  return (
    <WizardProvider initialEntityType={initialEntityType}>
      <InnerWizard onClose={onClose} onSuccess={onSuccess} />
    </WizardProvider>
  );
};
