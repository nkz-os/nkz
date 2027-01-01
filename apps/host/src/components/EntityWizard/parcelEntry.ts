/**
 * A new parcel is drawn in one place: the 3D map, over its aerial imagery.
 * Other screens link there instead of opening the wizard themselves.
 */

/** Who may create an element from the map; the same list gates the map's own add button. */
export const ENTITY_CREATOR_ROLES = ['PlatformAdmin', 'TenantAdmin', 'TechnicalConsultant', 'Farmer'];

/**
 * Who may register a sensor: the installer roles, the same list the Sensors page uses for its button.
 * The server decides in the end (a role outside this list gets its 403 there).
 */
export const DEVICE_CREATOR_ROLES = ['PlatformAdmin', 'TenantAdmin', 'TechnicalConsultant'];

/** Where the person came from, to take them back if they cancel. */
export type NewParcelOrigin = 'dashboard';
export type NewDeviceOrigin = 'sensors';

const PARAM = 'new';
const VALUE = 'parcel';
const FROM = 'from';

/** The page of the 3D map. */
export const NEW_PARCEL_PAGE = '/entities';

export function newParcelPath(from?: NewParcelOrigin): string {
  return `${NEW_PARCEL_PAGE}?${PARAM}=${VALUE}${from ? `&${FROM}=${from}` : ''}`;
}

export function readNewParcel(search: string): { requested: boolean; from: NewParcelOrigin | null } {
  const params = new URLSearchParams(search);
  return {
    requested: params.get(PARAM) === VALUE,
    from: params.get(FROM) === 'dashboard' ? 'dashboard' : null,
  };
}

/**
 * A sensor is placed on the same map, over the same imagery: only how its point is chosen changes.
 * Its steps, its datalogger step and what is sent stay those of the sensor wizard.
 */
const DEVICE_VALUE = 'device';

export function newDevicePath(from?: NewDeviceOrigin): string {
  return `${NEW_PARCEL_PAGE}?${PARAM}=${DEVICE_VALUE}${from ? `&${FROM}=${from}` : ''}`;
}

export function readNewDevice(search: string): { requested: boolean; from: NewDeviceOrigin | null } {
  const params = new URLSearchParams(search);
  return {
    requested: params.get(PARAM) === DEVICE_VALUE,
    from: params.get(FROM) === 'sensors' ? 'sensors' : null,
  };
}

/**
 * How the wizard starts for a request: a parcel goes straight to its outline; a sensor keeps every
 * step of its own wizard, type included, exactly as when it was opened from the Sensors page.
 */
export function wizardStartFor(request: { kind: 'parcel' | 'device' } | null): { initialEntityType?: string; skipTypeStep: boolean } {
  if (!request) return { skipTypeStep: false };
  return request.kind === 'device'
    ? { initialEntityType: 'Device', skipTypeStep: false }
    : { initialEntityType: 'AgriParcel', skipTypeStep: true };
}

/** The same address without the request, so a reload does not open the wizard again. */
export function withoutNewParcel(search: string): string {
  const params = new URLSearchParams(search);
  params.delete(PARAM);
  params.delete(FROM);
  const rest = params.toString();
  return rest ? `?${rest}` : '';
}
