import { useCallback, useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { readNewParcel, withoutNewParcel, type NewParcelOrigin } from './parcelEntry';

/**
 * A new parcel asked for from another screen (`?new=parcel`).
 * The request is used once: it leaves the address at once, so a reload does not repeat it,
 * and it is dropped for a person who may not create elements (same rule as the map's add button).
 */
export function useNewParcelRequest(mayCreate: boolean): {
  request: { from: NewParcelOrigin | null } | null;
  clear: () => void;
} {
  const navigate = useNavigate();
  const location = useLocation();
  const [request, setRequest] = useState<{ from: NewParcelOrigin | null } | null>(null);

  useEffect(() => {
    const asked = readNewParcel(location.search);
    if (!asked.requested) return;
    navigate({ pathname: location.pathname, search: withoutNewParcel(location.search) }, { replace: true });
    if (mayCreate) setRequest({ from: asked.from });
  }, [location.pathname, location.search, mayCreate, navigate]);

  const clear = useCallback(() => setRequest(null), []);
  return { request, clear };
}
