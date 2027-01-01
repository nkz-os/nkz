import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { readNewDevice, readNewParcel, withoutNewParcel, type NewDeviceOrigin, type NewParcelOrigin } from './parcelEntry';

export type NewElementRequest =
  | { kind: 'parcel'; from: NewParcelOrigin | null }
  | { kind: 'device'; from: NewDeviceOrigin | null };

/** Where a person who gives up is taken back to. */
const BACK: Record<NewParcelOrigin | NewDeviceOrigin, string> = { dashboard: '/dashboard', sensors: '/sensors' };

/**
 * A new parcel (`?new=parcel`) or a new sensor (`?new=device`) asked for from another screen.
 * The request is used once: it leaves the address at once, so a reload does not repeat it,
 * and it is dropped for a person who may not create that kind of element (same rule as the
 * button that sent them here).
 *
 * The wizard reports success and then closes, in that order: `created` before `closed`.
 * A person sent here who gives up goes back where they came from; one who created the element
 * stays on the map, where it now is.
 */
export function useNewParcelRequest(mayCreate: boolean, mayCreateDevice = false): {
  request: NewElementRequest | null;
  created: () => void;
  closed: () => void;
} {
  const navigate = useNavigate();
  const location = useLocation();
  const [request, setRequest] = useState<NewElementRequest | null>(null);

  useEffect(() => {
    const parcel = readNewParcel(location.search);
    const device = readNewDevice(location.search);
    if (!parcel.requested && !device.requested) return;
    navigate({ pathname: location.pathname, search: withoutNewParcel(location.search) }, { replace: true });
    if (parcel.requested && mayCreate) setRequest({ kind: 'parcel', from: parcel.from });
    else if (device.requested && mayCreateDevice) setRequest({ kind: 'device', from: device.from });
  }, [location.pathname, location.search, mayCreate, mayCreateDevice, navigate]);

  const wasCreated = useRef(false);
  const created = useCallback(() => { wasCreated.current = true; }, []);
  const closed = useCallback(() => {
    const back = !wasCreated.current && request?.from ? BACK[request.from] : null;
    wasCreated.current = false;
    setRequest(null);
    if (back) navigate(back);
  }, [request, navigate]);
  return { request, created, closed };
}
