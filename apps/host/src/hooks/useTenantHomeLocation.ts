// =============================================================================
// useTenantHomeLocation Hook
// =============================================================================
// Hook to get tenant's home location (replaces useTenantMunicipality).
//
// Resolution priority:
// 1. tenant_weather_locations with is_primary=true (coordinates or municipality)
// 2. First parcel's centroid (from Orion-LD AgriParcel geometry)
// 3. null → UI shows "Configure your location"
//
// International-ready: no dependency on catalog_municipalities.
// =============================================================================

import { useState, useEffect } from 'react';
import api from '@/services/api';
import { useWeatherPageReads } from '@/hooks/weatherPageReads';
import { readWeatherLocations } from '@/services/weatherReads';
import type { RetryWait } from '@/components/weather/weatherReading';
import { logger } from '@/utils/logger';
import { failureReason, type FailureReason } from '@/utils/requestFailure';

/* eslint-disable @typescript-eslint/no-explicit-any */

export interface HomeLocation {
  lat: number;
  lon: number;
  name: string;
  municipalityCode?: string;  // only for legacy Spain tenants
}

const samePlace = (a: HomeLocation | null, b: HomeLocation | null): boolean =>
  a === b || (a !== null && b !== null && a.lat === b.lat && a.lon === b.lon
    && a.name === b.name && a.municipalityCode === b.municipalityCode);

export const useTenantHomeLocation = () => {
  const [location, setLocation] = useState<HomeLocation | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<FailureReason | null>(null);
  // Set when the configured places could not be asked: the wait before a retry makes sense.
  const [retryWait, setRetryWait] = useState<RetryWait | null>(null);
  // Every card of a page that needs the home location shares one request for it. `version`
  // changes on a retry: what was answered is kept, only what failed is asked again.
  const { reads, version } = useWeatherPageReads();

  useEffect(() => {
    let current = true;

    const findHome = async (): Promise<HomeLocation | null> => {
      // 1. Try primary weather location (coordinates-based or legacy municipality)
      const configured = await reads.once('locations', readWeatherLocations);
      if (current) setRetryWait(configured.state === 'failed' ? { retryAfter: configured.retryAfter, at: configured.at } : null);
      const places: any[] = configured.state === 'data' ? configured.rows : [];
      const primary = places.find((place) => place.is_primary === true);
      if (primary && primary.latitude != null && primary.longitude != null) {
        return {
          lat: Number(primary.latitude),
          lon: Number(primary.longitude),
          name: primary.location_name || primary.municipality_name || primary.label || 'Home',
          municipalityCode: primary.municipality_code || undefined,
        };
      }

      // 2. Fallback: first parcel's centroid
      try {
        const parcels = await reads.once('parcels', () => api.listParcels());
        const firstParcel = parcels[0];
        const centroid = firstParcel ? extractCentroid(firstParcel) : null;
        if (firstParcel && centroid) {
          const parcelName =
            (firstParcel.name && typeof firstParcel.name === 'object' ? (firstParcel.name as any).value : null) ||
            (typeof firstParcel.name === 'string' ? firstParcel.name : null) ||
            firstParcel.id?.split(':').pop() ||
            'Parcel';
          return { lat: centroid.lat, lon: centroid.lon, name: String(parcelName) };
        }
      } catch (err) {
        logger.warn('[useTenantHomeLocation] Error loading parcels:', err);
      }

      // 3. No location found
      return null;
    };

    setLoading(true);
    setError(null);
    findHome().then(
      (found) => {
        if (!current) return;
        // The same place keeps its identity: the cards load again when it changes.
        setLocation((before) => (samePlace(before, found) ? before : found));
        setLoading(false);
      },
      (err: unknown) => {
        logger.error('[useTenantHomeLocation] Error:', err);
        if (!current) return;
        setError(failureReason(err));
        setLoading(false);
      },
    );
    return () => { current = false; };
  }, [reads, version]);

  return { location, loading, error, retryWait };
};

/**
 * Extract centroid (lat, lon) from a parcel entity's geometry.
 * Handles Point and Polygon GeoJSON from Orion-LD AgriParcel.
 */
function extractCentroid(parcel: any): { lat: number; lon: number } | null {
  // Try location attribute (NGSI-LD GeoProperty)
  const locAttr = parcel.location;
  if (!locAttr) return null;

  const locValue = locAttr.value || locAttr;
  if (!locValue) return null;

  const geomType = locValue.type;
  const coords = locValue.coordinates;

  if (geomType === 'Point' && Array.isArray(coords) && coords.length >= 2) {
    return { lon: Number(coords[0]), lat: Number(coords[1]) };
  }

  if ((geomType === 'Polygon' || geomType === 'MultiPolygon') && coords) {
    try {
      // Polygon: coordinates[0] is the outer ring
      // MultiPolygon: coordinates[0][0] is the first polygon's outer ring
      const ring =
        geomType === 'Polygon' ? coords[0] : coords[0]?.[0];
      if (!ring || ring.length === 0) return null;

      // Simple centroid: average of all ring points
      let sumLon = 0, sumLat = 0;
      for (const point of ring) {
        if (Array.isArray(point) && point.length >= 2) {
          sumLon += Number(point[0]);
          sumLat += Number(point[1]);
        }
      }
      return {
        lon: sumLon / ring.length,
        lat: sumLat / ring.length,
      };
    } catch {
      return null;
    }
  }

  return null;
}
