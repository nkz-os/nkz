import { useEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useWizard } from './WizardContext';
import { NEW_PARCEL_PAGE, newParcelPath } from './parcelEntry';

/**
 * A parcel is drawn on the 3D map and nowhere else. When the wizard is open on another
 * screen and the person picks "parcel", it closes there and opens on the map.
 */
export function ParcelGoesToMap({ onLeave }: { onLeave: () => void }) {
  const { entityType } = useWizard();
  const { pathname } = useLocation();
  const navigate = useNavigate();

  useEffect(() => {
    if (entityType !== 'AgriParcel' || pathname === NEW_PARCEL_PAGE) return;
    onLeave();
    navigate(newParcelPath(pathname === '/dashboard' ? 'dashboard' : undefined));
  }, [entityType, pathname, navigate, onLeave]);

  return null;
}
