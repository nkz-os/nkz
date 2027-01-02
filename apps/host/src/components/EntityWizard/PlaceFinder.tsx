import { useEffect, useRef, useState } from 'react';
import { LocateFixed, MapPin, Loader2 } from 'lucide-react';
import { Button, Input } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { useViewerOptional } from '@/context/ViewerContext';
import { useGeocoder } from '@/hooks/useGeocoder';
import { flyToForResult } from '@/utils/cameraFraming';
import type { GeocodeResult } from '@/types/geocode';

/* eslint-disable @typescript-eslint/no-explicit-any */
/**
 * Brings the map to the place where the parcel is, before drawing it: an account with no
 * parcels opens the map on the whole continent. Uses the map's own place search; the
 * device position is read only when the person asks for it. Going to a place starts the
 * drawing, because the map cannot be seen behind the wizard.
 */
/** `target` words the messages: the corners of a parcel, the spot of a sensor, or a way still to be chosen. */
export function PlaceFinder({ onArrived, target = 'outline' }: { onArrived?: () => void; target?: 'outline' | 'point' | 'choose' }) {
  const viewer = useViewerOptional();
  const cesiumViewer = viewer?.cesiumViewer;
  // No main map (the wizard opened outside it): nothing to bring anywhere.
  return cesiumViewer ? <PlaceSearch cesiumViewer={cesiumViewer} drawing={viewer?.mapMode === 'DRAW_GEOMETRY'} onArrived={onArrived} point={target === 'point'} choose={target === 'choose'} /> : null;
}

function PlaceSearch({ cesiumViewer, drawing, onArrived, point = false, choose = false }: { cesiumViewer: any; drawing: boolean; onArrived?: () => void; point?: boolean; choose?: boolean }) {
  const { t, language } = useI18n();
  const { results, loading, error, search, clear } = useGeocoder({ lang: language });
  const [query, setQuery] = useState('');
  const [went, setWent] = useState<string | null>(null);
  const [locating, setLocating] = useState(false);
  const [locationProblem, setLocationProblem] = useState(false);
  // A search has answered for what is typed now: until then "not found" would be a guess.
  const [settled, setSettled] = useState(false);
  const wasLoading = useRef(false);
  useEffect(() => {
    if (wasLoading.current && !loading) setSettled(true);
    wasLoading.current = loading;
  }, [loading]);
  // The device position answers late: act on it with what is current then, and not at all once gone.
  const arrived = useRef(onArrived);
  arrived.current = onArrived;
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  // The wizard covers the map: once there, it steps aside so the place can be seen and drawn on.
  const go = (result: GeocodeResult, message: string) => {
    flyToForResult(cesiumViewer, result);
    setWent(message);
    setQuery('');
    clear();
    arrived.current?.();
  };

  const goToMyPosition = () => {
    setLocating(true);
    setLocationProblem(false);
    navigator.geolocation.getCurrentPosition(
      (position) => {
        if (!mounted.current) return;
        setLocating(false);
        // Street height: close enough to tell one field from the next.
        go({
          label: '', lat: position.coords.latitude, lon: position.coords.longitude,
          bbox: null, type: 'street', countryCode: '',
        }, t(choose ? 'wizard.place.went_position_choose' : point ? 'wizard.place.went_position_point' : 'wizard.place.went_position'));
      },
      () => { if (mounted.current) { setLocating(false); setLocationProblem(true); } },
      { enableHighAccuracy: true, timeout: 15000 },
    );
  };

  const canLocate = typeof navigator !== 'undefined' && 'geolocation' in navigator;
  const searched = query.trim().length >= 2;

  return (
    <div className="space-y-2">
      <label htmlFor="place-finder" className="block text-sm font-medium text-nkz-text-primary">
        {t('wizard.place.label')}
      </label>
      <div className="flex flex-wrap gap-2">
        <Input
          id="place-finder"
          type="search"
          value={query}
          onChange={(e: any) => {
            setQuery(e.target.value); setWent(null); setLocationProblem(false); setSettled(false);
            search(e.target.value);
          }}
          placeholder={t('wizard.place.placeholder')}
          className="flex-1 min-w-0 px-3 py-2 border border-nkz-border rounded-lg text-sm"
          autoComplete="off"
        />
        {canLocate && (
          <Button type="button" variant="secondary" size="md" disabled={locating} onClick={goToMyPosition}
            leadingIcon={locating ? <Loader2 className="w-4 h-4 animate-spin" /> : <LocateFixed className="w-4 h-4" />}>
            {t('wizard.place.my_position')}
          </Button>
        )}
      </div>

      {searched && results.length > 0 && (
        <ul className="border border-nkz-border rounded-lg divide-y divide-nkz-border overflow-hidden">
          {results.map((result) => (
            <li key={`${result.lat},${result.lon},${result.label}`}>
              <Button type="button" variant="ghost" onClick={() => go(result, t(choose ? 'wizard.place.went_choose' : point ? 'wizard.place.went_point' : 'wizard.place.went', { place: result.name ?? result.label }))}
                className="w-full justify-start gap-2 px-3 py-2 text-left text-sm rounded-none">
                <MapPin className="w-4 h-4 shrink-0 text-nkz-text-muted" />
                <span className="min-w-0">
                  <span className="block truncate text-nkz-text-primary">{result.name ?? result.label}</span>
                  {result.secondary && <span className="block truncate text-xs text-nkz-text-muted">{result.secondary}</span>}
                </span>
              </Button>
            </li>
          ))}
        </ul>
      )}
      <p role="status" className="text-xs text-nkz-text-muted">
        {went && (drawing || choose) ? went
          : locationProblem ? t('wizard.place.position_unavailable')
          : error ? t('wizard.place.search_unavailable')
          : searched && results.length === 0 ? t(settled && !loading ? 'wizard.place.no_results' : 'wizard.place.searching')
          : t(choose ? 'wizard.place.hint_choose' : point ? 'wizard.place.hint_point' : 'wizard.place.hint')}
      </p>
    </div>
  );
}
