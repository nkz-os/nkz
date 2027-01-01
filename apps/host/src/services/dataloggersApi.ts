/**
 * Sensors API (entity-manager, through the api-gateway): dataloggers, sensor
 * registration and sensor profiles.
 *
 * SECURITY: a datalogger password is returned once (create, rotate). Callers keep
 * it only in the component that shows it and must never log or persist it.
 */
import api from './api';

export type DataloggerKind = 'datak' | 'generic_mqtt';
export type DataloggerStatus = 'active' | 'revoked';

export const DATALOGGER_KINDS: readonly DataloggerKind[] = ['datak', 'generic_mqtt'];

/** Roles the API lets set up dataloggers and the sensors on them (a Farmer gets 403). */
export const DATALOGGER_INSTALLER_ROLES = ['PlatformAdmin', 'TenantAdmin', 'TechnicalConsultant'];

export interface DataloggerDevice {
  externalId: string;
  deviceUrn: string;
}

export interface Datalogger {
  id: string;
  name: string;
  kind: DataloggerKind;
  username: string;
  status: DataloggerStatus;
  created_at?: string | null;
  devices: DataloggerDevice[];
  /** The datalogger's gateway device; null when the platform shows none (feature off, no id yet, or unreadable). */
  gateway: DataloggerGateway | null;
}

/** Liveness of a datalogger's gateway device. `lastSeen` is the arrival time of its last beacon. */
export interface DataloggerGateway {
  urn: string;
  /** ISO-8601, or null when no beacon has arrived yet. */
  lastSeen: string | null;
  /** dBm. */
  rssi: number | null;
  softwareVersion: string | null;
}

/** What a datalogger of kind generic_mqtt must publish to be seen as alive. */
export interface DataloggerBeacon {
  topic: string;
  intervalSeconds: number;
}

/** MQTT endpoint as the backend answers it: either usable, or the reason it is not. */
export interface MqttEndpoint {
  configured?: boolean;
  reason?: string;
  host?: string;
  port?: number;
  protocol?: string;
  username?: string;
  password?: string | null;
  apikey?: string;
}

export interface CreatedDatalogger {
  id: string;
  mqtt: MqttEndpoint;
  devices: DataloggerDevice[];
}

export interface DataloggerConfig {
  datalogger_id: string;
  name: string;
  mqtt: MqttEndpoint;
  devices: Array<{
    externalId: string;
    name: string;
    topic: string;
    measurements: Array<{ key: string; sdmAttribute: string | null; unit: string | null }>;
  }>;
  /** Only once the gateway is provisioned. */
  beacon?: DataloggerBeacon;
}

export interface RegisterSensorRequest {
  external_id: string;
  name: string;
  profile: string;
  location: { lat: number; lon: number };
  /** Owner first; at least one AgriParcel URN. */
  controlledAsset: string[];
  datalogger_id: string;
  healthConfig?: Record<string, unknown>;
  calibrationConfig?: Record<string, unknown>;
  metadata?: Record<string, unknown>;
  observesFeature?: string;
  observationContext?: Record<string, unknown>;
  /** Keyed by the profile measurement's `sdmAttribute`. */
  channelOverrides?: Record<string, { observesFeature?: string; observationContext?: Record<string, unknown> }>;
  mobility?: 'fixed' | 'mobile';
  /** ISO-8601 with offset; not in the future. */
  validFrom?: string;
}

export interface RegisteredSensor {
  entity_id: string;
  topic: string;
  datalogger_id: string;
  needs_rotation?: boolean;
}

export interface SensorProfile {
  code: string;
  name: string;
  description?: string;
  sdm_entity_type?: string;
  sdm_attributes?: string[];
  health_defaults?: Record<string, { minValid?: number; maxValid?: number; maxStagnantHours?: number }>;
}

const BASE = '/api/sensors';
const enc = encodeURIComponent;

const orNull = <T,>(value: unknown, ok: (v: unknown) => v is T): T | null => (ok(value) ? value : null);
const isString = (v: unknown): v is string => typeof v === 'string' && v !== '';
const isNumber = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/** The `gateway` member of a list item; anything that is not the documented shape is null. */
export function parseGateway(raw: unknown): DataloggerGateway | null {
  if (!raw || typeof raw !== 'object') return null;
  const g = raw as Record<string, unknown>;
  if (!isString(g.urn)) return null;
  return {
    urn: g.urn,
    lastSeen: orNull(g.lastSeen, isString),
    rssi: orNull(g.rssi, isNumber),
    softwareVersion: orNull(g.softwareVersion, isString),
  };
}

/** The `beacon` member of a config; absent unless it has a topic and an interval. */
export function parseBeacon(raw: unknown): DataloggerBeacon | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const b = raw as Record<string, unknown>;
  if (!isString(b.topic) || !isNumber(b.intervalSeconds)) return undefined;
  return { topic: b.topic, intervalSeconds: b.intervalSeconds };
}

export async function listDataloggers(): Promise<Datalogger[]> {
  const res = await api.get(`${BASE}/dataloggers`);
  if (!Array.isArray(res.data)) return [];
  return res.data.map((d: Datalogger) => ({ ...d, gateway: parseGateway((d as { gateway?: unknown }).gateway) }));
}

export async function createDatalogger(name: string, kind: DataloggerKind): Promise<CreatedDatalogger> {
  const res = await api.post(`${BASE}/dataloggers`, { name, kind });
  return res.data;
}

export async function getDataloggerConfig(id: string): Promise<DataloggerConfig> {
  const res = await api.get(`${BASE}/dataloggers/${enc(id)}/config`);
  const beacon = parseBeacon(res.data?.beacon);
  const { beacon: _raw, ...rest } = res.data ?? {};
  return beacon ? { ...rest, beacon } : rest;
}

export async function rotateDatalogger(id: string): Promise<{ password: string }> {
  const res = await api.post(`${BASE}/dataloggers/${enc(id)}/rotate`);
  return res.data;
}

export async function revokeDatalogger(id: string): Promise<void> {
  await api.post(`${BASE}/dataloggers/${enc(id)}/revoke`);
}

export async function enableDatalogger(id: string): Promise<void> {
  await api.post(`${BASE}/dataloggers/${enc(id)}/enable`);
}

export async function deleteDatalogger(id: string): Promise<void> {
  await api.delete(`${BASE}/dataloggers/${enc(id)}`);
}

export async function registerSensor(body: RegisterSensorRequest): Promise<RegisteredSensor> {
  const res = await api.post(`${BASE}/register`, body);
  return res.data;
}

export async function listSensorProfiles(): Promise<SensorProfile[]> {
  const res = await api.get(`${BASE}/profiles`);
  return Array.isArray(res.data?.profiles) ? res.data.profiles : [];
}

export interface DeviceDeployment {
  id: string;
  device_urn: string;
  /** ISO-8601. */
  valid_from: string;
  /** null while the deployment is open. */
  valid_to: string | null;
  observesFeature: string | null;
  observationContext: Record<string, unknown>;
  channelOverrides: Record<string, { observesFeature?: string; observationContext?: Record<string, unknown> }>;
  mobility: 'fixed' | 'mobile';
  location: { lat: number; lon: number } | null;
}

export interface MoveDeploymentRequest {
  validFrom?: string;
  /** null = no feature. */
  observesFeature?: string | null;
  observationContext?: Record<string, unknown>;
  channelOverrides?: DeviceDeployment['channelOverrides'];
  mobility?: 'fixed' | 'mobile';
  location?: { lat: number; lon: number };
  reason: string;
}

/** `mobility` is not accepted on a correction (the server answers 400). */
export interface CorrectDeploymentRequest {
  validFrom?: string;
  validTo?: string | null;
  /** null = no feature. */
  observesFeature?: string | null;
  observationContext?: Record<string, unknown>;
  channelOverrides?: DeviceDeployment['channelOverrides'];
  location?: { lat: number; lon: number };
  reason: string;
}

/** Deployments of a device, newest first. Installer role only. */
export async function listDeviceDeployments(deviceUrn: string): Promise<DeviceDeployment[]> {
  const res = await api.get(`${BASE}/devices/${enc(deviceUrn)}/deployments`);
  return Array.isArray(res.data?.deployments) ? res.data.deployments : [];
}

/** Close the current deployment and open a new one (move / change context). */
export async function moveDeviceDeployment(
  deviceUrn: string,
  body: MoveDeploymentRequest,
): Promise<DeviceDeployment> {
  const res = await api.post(`${BASE}/devices/${enc(deviceUrn)}/deployments`, body);
  return res.data;
}

/** Fix a deployment in place. */
export async function correctDeployment(
  deploymentId: string,
  body: CorrectDeploymentRequest,
): Promise<DeviceDeployment> {
  const res = await api.put(`${BASE}/deployments/${enc(deploymentId)}`, body);
  return res.data;
}

/** Server error text of a failed call, or the fallback. */
export function apiErrorMessage(err: unknown, fallback: string): string {
  const e = err as { response?: { data?: { error?: unknown } }; message?: unknown };
  const serverText = e?.response?.data?.error;
  const step = (e?.response?.data as { step?: unknown } | undefined)?.step;
  if (typeof serverText === 'string' && serverText) {
    return typeof step === 'string' && step ? `${serverText} (${step})` : serverText;
  }
  return typeof e?.message === 'string' && e.message ? e.message : fallback;
}

/** Fields of a failed call that screens decide on. `status` is a number or null; each other field is a string, and null when absent, not a string or empty. */
export interface ApiErrorBody {
  status: number | null;
  error: string | null;
  step: string | null;
  outputUid: string | null;
  problem: string | null;
  entityId: string | null;
  externalId: string | null;
}

/** Structured view of a failed call. Decide on `status` + `error` + `step`, never on message text. */
export function apiErrorBody(err: unknown): ApiErrorBody {
  const response = (err as { response?: { status?: unknown; data?: unknown } } | null | undefined)?.response;
  const data = response?.data && typeof response.data === 'object' ? (response.data as Record<string, unknown>) : {};
  return {
    status: orNull(response?.status, isNumber),
    error: orNull(data.error, isString),
    step: orNull(data.step, isString),
    outputUid: orNull(data.outputUid, isString),
    problem: orNull(data.problem, isString),
    entityId: orNull(data.entity_id, isString),
    externalId: orNull(data.externalId, isString),
  };
}

// ---------------------------------------------------------------------------
// Datalogger link: pairing, declared sensors, placing them (installer role).
// ---------------------------------------------------------------------------

/** `declared_only`: the platform sends the logger nothing; `platform`: the platform routes. */
export type LinkRoutingState = 'declared_only' | 'platform';

export interface PairingCode {
  /** Shown once; the server keeps only its hash. */
  code: string;
  /** ISO-8601 with offset. */
  expiresAt: string;
  /** The effective value; can differ from what was asked (the platform forces a new password after a revoke). */
  issueMqttPassword: boolean;
  /** True when no device is linked to the logger yet. */
  defaultIssueMqttPassword: boolean;
}

export type LinkOutputProblem = 'duplicate_name' | 'unit_unknown' | 'no_parameter' | 'unit_mismatch';

export interface LinkOutput {
  outputUid: string;
  name: string;
  unit: string | null;
  valueType: 'Number' | 'Text';
  /** False once the logger no longer declares it. */
  declared: boolean;
  /** Two outputs of the sensor share the name: it cannot be assigned. */
  duplicateName: boolean;
  /** Suggested parameter; can be non-null together with `problem` (it only prefills). */
  proposal: { sdmAttribute: string; unitCode: string | null; statistics: string[] } | null;
  /** Why the output cannot be assigned now; null = it can. */
  problem: LinkOutputProblem | null;
  /** What the sensor's profile publishes for this output; null = not published, or unknown when `assignedUnavailable`. */
  assigned: { sdmAttribute: string; statistics: string[] } | null;
  /** The declared unit checked against the parameter it is assigned to; routing is not changed by it. */
  assignedProblem: 'unit_unknown' | 'unit_mismatch' | null;
  /** The main value the declared unit imposes whatever the parameter (an angle: `last`); null or absent = none. */
  unitStatistic?: 'last' | null;
}

export interface LinkSensor {
  sensorUid: string;
  name: string;
  description: string | null;
  /** `incomplete`: a placement was started and not finished. */
  state: 'pending' | 'incomplete' | 'connected';
  /** False once the logger no longer declares it. */
  declared: boolean;
  active: boolean;
  readOnly: boolean;
  resumedAt: string | null;
  externalId: string | null;
  deviceUrn: string | null;
  /** The changed profile was saved but the device update was not confirmed; blocks every rebuild of this logger. */
  deviceUpdatePending: boolean;
  /** Window of a placed sensor's profile; null for a sensor not placed through the link. */
  windowSeconds: number | null;
  /** True only for a connected sensor placed through the link; false for pending, incomplete and legacy sensors. */
  outputsEditable: boolean;
  /**
   * A conversion to its own profile is half done: only the conversion call finishes it, and its outputs
   * must not be changed or resent meanwhile. Older servers omit it (read as false).
   */
  adoptPending?: boolean;
  /** The medium saved for a placed sensor (an empty context: none); null = not placed. Older servers omit it. */
  observation?: {
    observationContext: Record<string, unknown>;
    channelOverrides: Record<string, { observationContext?: Record<string, unknown> }>;
  } | null;
  outputs: LinkOutput[];
}

export type LinkRejectionReason =
  | 'malformed'
  | 'duplicate_output'
  | 'unknown_id'
  | 'bad_external_id'
  | 'omits_published'
  | 'cutover_mismatch';

export interface LinkReportDetail {
  sensorUid?: string;
  outputUid?: string;
  name?: string;
  problem: string;
}

export interface LinkStatus {
  /** True while a credential exists; false after unpair or revoke, with everything else kept. */
  paired: boolean;
  /** True when the broker could not describe a legacy connected sensor: its outputs' `assigned: null` means unknown. */
  assignedUnavailable: boolean;
  /** Null only for a logger that never paired. */
  routingState: LinkRoutingState | null;
  /** The last rebuild failed: the logger may hold an older routing document. */
  routingStale: boolean;
  lastSeenAt: string | null;
  software: { name: string; version: string } | null;
  declaration: {
    receivedAt: string | null;
    /**
     * Why the logger's last declaration was refused (the previous one stays in force).
     * Known values: invalid, too_large, too_many_sensors, too_many_outputs; any other value takes the `unknown` locale key.
     */
    error: string | null;
  };
  routing: {
    /** 0 = no document built yet; null = no link row. */
    version: number | null;
    /** Version of the document the logger last reported on as the current one. */
    appliedVersion: number | null;
    /** Outlives its version: after a rejected v2 and a new v3 it still reads `rejected` for version 2. */
    appliedResult: 'applied' | 'rejected' | null;
    appliedAt: string | null;
    /** The last report the logger sent; can belong to a version older than `routing.version`. */
    report: {
      version: number;
      hash: string;
      result: 'applied' | 'rejected';
      reason: LinkRejectionReason | null;
      details: LinkReportDetail[];
    } | null;
  };
  /** The only parameters an output can be assigned to; empty = nothing can be assigned. */
  parameters: Array<{
    sdmAttribute: string;
    unitCode: string | null;
    unit?: string | null;
    defaultMedium?: string | null;
    defaultStatistic?: string | null;
  }>;
  sensors: LinkSensor[];
}

export interface PlaceSensorRequest {
  name: string;
  location: { lat: number; lon: number };
  /** Parcel URNs, owner first. */
  controlledAsset: string[];
  /** Whole seconds, at least 60, dividing a day. */
  windowSeconds: number;
  outputs: Array<{ outputUid: string; sdmAttribute: string; statistics: string[] }>;
  /** The medium the sensor measures; the server refuses a placement without it. */
  observationContext: Record<string, unknown>;
  /** By `sdmAttribute`: the outputs that measure another medium. */
  channelOverrides: Record<string, { observationContext: Record<string, unknown> }>;
}

export interface ChangeOutputsRequest {
  /** null = the profile has no window (a retry of a pending update sends back what the platform holds; the edit dialog always sends a number). */
  windowSeconds: number | null;
  outputs: PlaceSensorRequest['outputs'];
}

/** Issue a pairing code (valid for one datalogger at a time: a new call invalidates the earlier code). */
export async function createPairingCode(id: string, issueMqttPassword?: boolean): Promise<PairingCode> {
  const body = issueMqttPassword === undefined ? {} : { issueMqttPassword };
  const res = await api.post(`${BASE}/dataloggers/${enc(id)}/pairing-code`, body);
  return res.data;
}

export async function getLinkStatus(id: string): Promise<LinkStatus> {
  const res = await api.get(`${BASE}/dataloggers/${enc(id)}/link`);
  return res.data;
}

/** Start routing (declared_only -> platform) or rebuild the routing document; idempotent. */
export async function activateLink(id: string): Promise<{ routingState: LinkRoutingState; routingVersion: number }> {
  const res = await api.post(`${BASE}/dataloggers/${enc(id)}/link/activate`);
  return res.data;
}

/** Place a declared sensor: creates its device. 200 + `resumed` finishes an earlier attempt. */
export async function placeSensor(
  id: string,
  sensorUid: string,
  body: PlaceSensorRequest,
): Promise<{ entity_id: string; externalId: string; resumed?: boolean; needs_rotation?: boolean }> {
  const res = await api.post(`${BASE}/dataloggers/${enc(id)}/link/sensors/${enc(sensorUid)}/confirm`, body);
  return res.data;
}

/** Replace the outputs and window of a placed sensor; outputs left out become unassigned. */
export async function changeSensorOutputs(
  id: string,
  sensorUid: string,
  body: ChangeOutputsRequest,
): Promise<{ entity_id: string; externalId: string; outputs: unknown }> {
  const res = await api.put(`${BASE}/dataloggers/${enc(id)}/link/sensors/${enc(sensorUid)}/outputs`, body);
  return res.data;
}

/** Tell the logger to stop publishing an output (409 `output_is_assigned` while it is assigned). */
export async function stopOutput(id: string, outputUid: string): Promise<void> {
  await api.post(`${BASE}/dataloggers/${enc(id)}/link/outputs/${enc(outputUid)}/stop`);
}

/** Remove the logger's credential; sensors, devices and routing history stay. */
export async function unpairDatalogger(id: string): Promise<void> {
  await api.delete(`${BASE}/dataloggers/${enc(id)}/link`);
}
