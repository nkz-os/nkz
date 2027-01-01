import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { readNewParcel, withoutNewParcel, type NewParcelOrigin } from './parcelEntry';

/**
 * A new parcel asked for from another screen (`?new=parcel`).
 * The request is used once: it leaves the address at once, so a reload does not repeat it,
 * and it is dropped for a person who may not create elements (same rule as the map's add button).
 *
 * The wizard reports success and then closes, in that order: `created` before `closed`.
 * A person sent here who gives up goes back where they came from; one who created the parcel
 * stays on the map, where it now is.
 */
export function useNewParcelRequest(mayCreate: boolean): {
  request: { from: NewParcelOrigin | null } | null;
  created: () => void;
  closed: () => void;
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

  const wasCreated = useRef(false);
  const created = useCallback(() => { wasCreated.current = true; }, []);
  const closed = useCallback(() => {
    const goBack = !wasCreated.current && request?.from === 'dashboard';
    wasCreated.current = false;
    setRequest(null);
    if (goBack) navigate('/dashboard');
  }, [request, navigate]);
  return { request, created, closed };
}
