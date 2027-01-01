/**
 * A new parcel is drawn in one place: the 3D map, over its aerial imagery.
 * Other screens link there instead of opening the wizard themselves.
 */

/** Who may create an element from the map; the same list gates the map's own add button. */
export const ENTITY_CREATOR_ROLES = ['PlatformAdmin', 'TenantAdmin', 'TechnicalConsultant', 'Farmer'];

/** Where the person came from, to take them back if they cancel. */
export type NewParcelOrigin = 'dashboard';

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

/** The same address without the request, so a reload does not open the wizard again. */
export function withoutNewParcel(search: string): string {
  const params = new URLSearchParams(search);
  params.delete(PARAM);
  params.delete(FROM);
  const rest = params.toString();
  return rest ? `?${rest}` : '';
}
