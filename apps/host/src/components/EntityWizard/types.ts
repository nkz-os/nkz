import type { Geometry, Polygon, MultiPolygon } from 'geojson';
import type { ParentEntity } from './ParentEntitySelector';
import type { DataloggerKind } from '@/services/dataloggersApi';
import type { ObservationContext } from '@/utils/observationContext';

// Re-export from existing sub-components for central access
export type { ParentEntity } from './ParentEntitySelector';

// ─── EntityWizard public props ────────────────────────────────────────────────

export interface EntityWizardProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess?: () => void;
  /** A module created the parcel on its own; called after `onSuccess` and `onClose`. */
  onParcelCreated?: (parcel: { id: string; name: string }) => void;
  initialEntityType?: string;
  /** With a preset type, start on the step after the type picker. */
  skipTypeStep?: boolean;
}

// ─── Geometry helpers ─────────────────────────────────────────────────────────

export type GeometryType = 'Point' | 'Polygon' | 'LineString' | 'MultiLineString';

/** GeoJSON geometry stored in NGSI-LD as GeoProperty */
export type EntityGeometry = Geometry;

/** Parent entity geometry is always an area type */
export type ParentGeometry = Polygon | MultiPolygon;

// ─── Form data — discriminated union per macro category ──────────────────────
//
// Rules:
//   - `macroCategory` is the TypeScript discriminator — never omit it.
//   - `geometry` is the committed GeoJSON result (Point/Polygon/…).
//     lat/lon are NOT stored separately; derive them from geometry when needed.
//   - `additionalAttributes` holds dynamic SDM schema fields (schema-driven
//     inputs rendered from /api/sdm/entities/<type>/schema).
//   - `placementState` lives in the shell (index.tsx) as a local useReducer,
//     NOT here — it is ephemeral UI state, not backend payload.

interface BaseFormData {
  name: string;
  description?: string;
  geometry: EntityGeometry | null;
  defaultIconKey?: string;
  iconUrl?: string;
  model3DUrl?: string;
  modelScale?: number;
  modelRotation?: [number, number, number];
}

export interface GeoAssetFormData extends BaseFormData {
  macroCategory: 'assets';
  geometryType: GeometryType;
  parentEntity: import('./ParentEntitySelector').ParentEntity | null;
  isSubdivision: boolean;

  // AgriParcel first-class fields (previously buried in [key: string]: any)
  municipality?: string;
  province?: string;
  cadastralReference?: string;
  cropType?: string;

  // Dynamic attributes from SDM schema for all other asset types
  additionalAttributes: Record<string, string | number>;
}

export interface IoTSensorFormData extends BaseFormData {
  macroCategory: 'sensors';
  geometryType: 'Point'; // Sensors are always point locations
  deviceProfileId: string | null;
  /** Parcels the sensor measures (`controlledAsset`); required for `Device`. */
  parcels: ParentEntity[];
  /** Solar park that owns the sensor (first `controlledAsset` entry); null = the parcel owns it. */
  ownerParkId?: string | null;
  additionalAttributes: Record<string, string | number>;

  // Device only: where the readings arrive from (existing datalogger or a new one)
  // and the id the datalogger publishes under (`externalId`, part of the MQTT topic).
  dataloggerMode?: 'existing' | 'new';
  dataloggerId?: string;
  newDataloggerName?: string;
  newDataloggerKind?: DataloggerKind;
  externalId?: string;

  // Sensor health monitoring & calibration configuration
  // (stored in form state for submission to POST /api/sensors)
  healthConfig?: Record<string, unknown> & { communicationTimeoutHours?: number };
  calibrationConfig?: Record<string, unknown>;

  // Device only: what the sensor observes (all optional; sent only when set).
  /** URN of the observed feature; with medium `equipment` empty means the device itself. */
  observesFeature?: string;
  observationContext?: ObservationContext;
  /** Per-channel overrides keyed by the profile measurement's `sdmAttribute`. */
  channelOverrides?: Record<string, { observesFeature?: string; observationContext?: ObservationContext }>;
  mobility?: 'fixed' | 'mobile';
  /** ISO-8601 with offset: installed since. */
  validFrom?: string;
}

export interface FleetFormData extends BaseFormData {
  macroCategory: 'fleet';
  geometryType: 'Point'; // Fleet base/current location
  robotType?: string;
  rosNamespace?: string;
  manufacturer?: string;
  serialNumber?: string;
  isobusCompatible?: boolean;
  /** ManufacturingMachine role; tractor when absent (gis-routing lists machines by it). */
  category?: 'tractor' | 'implement';
  /** ManufacturingMachine geometry by attribute key (see EntityEditor attributeSchemas); absent = not given. */
  machineGeometry?: Record<string, number | string>;
  additionalAttributes: Record<string, string | number>;
}

export type WizardFormData = GeoAssetFormData | IoTSensorFormData | FleetFormData;

/** Inferred from the discriminated union — avoids manual 'assets' | 'sensors' | 'fleet' */
export type MacroCategory = WizardFormData['macroCategory'];

// ─── Step configuration ───────────────────────────────────────────────────────

export type StepId =
  | 'type'
  | 'geo-config'
  | 'iot-config'
  | 'datalogger'
  | 'fleet-config'
  | 'geometry'
  | 'visualization'
  | 'summary';

export interface StepConfig {
  id: StepId;
  label: string;
}

export const STEP_CONFIGS: Record<MacroCategory, StepConfig[]> = {
  assets: [
    { id: 'type', label: 'wizard.steps.type' },
    { id: 'geo-config', label: 'wizard.steps.data' },
    { id: 'geometry', label: 'wizard.steps.geometry' },
    { id: 'visualization', label: 'wizard.steps.visual' },
    { id: 'summary', label: 'wizard.steps.summary' },
  ],
  sensors: [
    { id: 'type', label: 'wizard.steps.type' },
    { id: 'iot-config', label: 'wizard.steps.data' },
    { id: 'datalogger', label: 'wizard.steps.datalogger' },
    { id: 'geometry', label: 'wizard.steps.location' },
    { id: 'summary', label: 'wizard.steps.summary' },
  ],
  fleet: [
    { id: 'type', label: 'wizard.steps.type' },
    { id: 'fleet-config', label: 'wizard.steps.data' },
    { id: 'geometry', label: 'wizard.steps.location' },
    { id: 'visualization', label: 'wizard.steps.visual' },
    { id: 'summary', label: 'wizard.steps.summary' },
  ],
};

/** Steps shown before a category is known (only type selection) */
export const INITIAL_STEPS: StepConfig[] = [{ id: 'type', label: 'wizard.steps.type' }];
