// =============================================================================
// Parcel Details Panel - Shows cadastral information for selected parcel
// =============================================================================
import { logger } from '@/utils/logger';

import React, { useState, useEffect } from 'react';
import { MapPin, Ruler, Building2, Calendar, FileText, X, Loader2 } from 'lucide-react';
import { ParcelAgroStatusDetail } from './ParcelAgroStatusDetail';
import { ParcelModulesPanel } from './ParcelModulesPanel';
import { ParcelAlertsPanel } from './ParcelAlertsPanel';
import type { Parcel } from '@/types';
import api from '@/services/api';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { countryLabel, parcelCountry } from './parcelCountry';

// Helper function to calculate polygon centroid
const calculatePolygonCentroid = (coordinates: number[][][]): { lon: number; lat: number } | null => {
    if (!coordinates || !coordinates[0] || coordinates[0].length === 0) {
        return null;
    }

    const ring = coordinates[0];
    let sumLon = 0;
    let sumLat = 0;
    let count = 0;

    ring.forEach((point: number[]) => {
        if (point && point.length >= 2 && typeof point[0] === 'number' && typeof point[1] === 'number') {
            sumLon += point[0];
            sumLat += point[1];
            count++;
        }
    });

    if (count === 0) return null;

    return {
        lon: sumLon / count,
        lat: sumLat / count,
    };
};

interface ParcelDetailsPanelProps {
    parcel: Parcel | null;
    onClose: () => void;
}

interface LocationInfo {
    coordinates?: { lat: number; lon: number };
    elevation?: number; // Elevation in meters
    municipality?: string;
    province?: string;
    autonomousCommunity?: string;
    country?: string;
    hasLocation: boolean;
    population?: number; // Population if available
}

export const ParcelDetailsPanel: React.FC<ParcelDetailsPanelProps> = ({
    parcel,
    onClose,
}) => {
    const { t, language } = useI18n();
    const [locationInfo, setLocationInfo] = useState<LocationInfo | null>(null);
    const [loadingLocation, setLoadingLocation] = useState(false);

    // Extract coordinates and get municipality info
    useEffect(() => {
        if (!parcel) {
            setLocationInfo(null);
            return;
        }

        const extractLocationInfo = async () => {
            setLoadingLocation(true);
            try {
                let coordinates: { lat: number; lon: number } | undefined = undefined;

                // Try to extract coordinates from location.value (NGSI-LD format)
                const locationValue = parcel.location?.value;
                if (locationValue) {
                    if (locationValue.type === 'Point' && locationValue.coordinates) {
                        // Point: [lon, lat]
                        const coords = locationValue.coordinates as [number, number];
                        coordinates = { lon: coords[0], lat: coords[1] };
                    } else if (locationValue.type === 'Polygon' && locationValue.coordinates) {
                        // Polygon: calculate centroid
                        try {
                            // Polygon coordinates are number[][][] (array of rings, each ring is array of points)
                            const coords = locationValue.coordinates;
                            if (Array.isArray(coords) && coords.length > 0 && Array.isArray(coords[0]) && Array.isArray(coords[0][0])) {
                                const polygonCoords = coords as unknown as number[][][];
                                const centroid = calculatePolygonCentroid(polygonCoords);
                                if (centroid) {
                                    coordinates = centroid;
                                }
                            }
                        } catch (e) {
                            logger.warn('Error calculating polygon centroid:', e);
                        }
                    }
                }

                // Also check geometry (simplified format)
                if (!coordinates && parcel.geometry) {
                    if (parcel.geometry.type === 'Point' && Array.isArray(parcel.geometry.coordinates)) {
                        const coords = parcel.geometry.coordinates as [number, number];
                        coordinates = { lon: coords[0], lat: coords[1] };
                    } else if (parcel.geometry.type === 'Polygon' && Array.isArray(parcel.geometry.coordinates)) {
                        // Calculate centroid from polygon
                        try {
                            const coords = parcel.geometry.coordinates;
                            // Verify it's a proper Polygon structure (number[][][])
                            if (Array.isArray(coords) && coords.length > 0 && Array.isArray(coords[0]) && Array.isArray(coords[0][0])) {
                                const polygonCoords = coords as unknown as number[][][];
                                const centroid = calculatePolygonCentroid(polygonCoords);
                                if (centroid) {
                                    coordinates = centroid;
                                }
                            }
                        } catch (e) {
                            logger.warn('Error calculating polygon centroid from geometry:', e);
                        }
                    }
                }

                // Priority 1: If we have coordinates, always recalculate municipality from coordinates
                // This ensures accuracy even if stored municipality is incorrect
                // Only use stored municipality if we don't have coordinates
                if (coordinates) {
                    logger.debug(`[ParcelDetailsPanel] Calculating municipality from coordinates:`, coordinates.lat, coordinates.lon);
                    try {
                        // Get municipality info (elevation removed — was calling external
                        // open-elevation.com without auth, causing CORS errors.
                        // The platform elevation API is available via /api/elevation/point).
                        const [municipalityData] = await Promise.all([
                            api.getNearestMunicipality(
                                coordinates.lat,
                                coordinates.lon
                            ).catch((err) => {
                                logger.error('[ParcelDetailsPanel] Error getting nearest municipality:', err);
                                return null;
                            }),
                        ]);

                        logger.debug('[ParcelDetailsPanel] Municipality data received:', municipalityData);
                        logger.debug('[ParcelDetailsPanel] Full response structure:', JSON.stringify(municipalityData, null, 2));

                        if (municipalityData && municipalityData.municipality) {
                            // Use calculated municipality from coordinates (most accurate)
                            const calculatedMunicipality = municipalityData.municipality.name;
                            const distance = municipalityData.municipality.distance_km;
                            logger.debug(`[ParcelDetailsPanel] Using calculated municipality: ${calculatedMunicipality} (distance: ${distance?.toFixed(2)}km, stored was: ${parcel.municipality || 'none'})`);

                            // Warn if distance is suspiciously large (might be wrong municipality)
                            if (distance && distance > 5) {
                                logger.warn(`[ParcelDetailsPanel] ⚠️ Municipality found is ${distance.toFixed(2)}km away - might be incorrect!`);
                            }

                            setLocationInfo({
                                coordinates,
                                elevation: undefined,
                                municipality: calculatedMunicipality,
                                province: municipalityData.municipality.province,
                                autonomousCommunity: municipalityData.municipality.autonomous_community,
                                country: parcelCountry(municipalityData.municipality, parcel),
                                hasLocation: true,
                                // Population might be available in municipality data
                                population: municipalityData.municipality.population,
                            });
                            setLoadingLocation(false);
                            return;
                        } else {
                            logger.warn('[ParcelDetailsPanel] No municipality found from coordinates, using stored:', parcel.municipality);
                            logger.warn('[ParcelDetailsPanel] Response was:', municipalityData);
                            // Coordinates but no municipality found - fallback to stored municipality
                            if (parcel.municipality) {
                                setLocationInfo({
                                    coordinates,
                                    elevation: undefined,
                                    municipality: parcel.municipality,
                                    province: parcel.province || undefined,
                                    country: parcelCountry(null, parcel),
                                    hasLocation: true,
                                });
                                setLoadingLocation(false);
                                return;
                            }
                        }
                    } catch (err) {
                        logger.warn('Error calculating municipality from coordinates:', err);
                        // Fallback to stored municipality if calculation fails
                        if (parcel.municipality) {
                            setLocationInfo({
                                coordinates,
                                municipality: parcel.municipality,
                                province: parcel.province || undefined,
                                country: parcelCountry(null, parcel),
                                hasLocation: true,
                            });
                            setLoadingLocation(false);
                            return;
                        }
                    }
                }

                // Priority 2: Use stored municipality only if we don't have coordinates
                if (parcel.municipality && !coordinates) {
                    setLocationInfo({
                        municipality: parcel.municipality,
                        province: parcel.province || undefined,
                        country: parcelCountry(null, parcel),
                        hasLocation: false,
                    });
                    setLoadingLocation(false);
                    return;
                }

                // Fallback: No coordinates and no stored municipality
                if (!coordinates && !parcel.municipality) {
                    setLocationInfo({
                        country: parcelCountry(null, parcel),
                        hasLocation: false,
                    });
                }
            } catch (err) {
                logger.error('Error extracting location info:', err);
                setLocationInfo({
                    country: parcelCountry(null, parcel),
                    hasLocation: false,
                });
            } finally {
                setLoadingLocation(false);
            }
        };

        extractLocationInfo();
    }, [parcel]);

    if (!parcel) {
        return (
            <div className="h-full flex items-center justify-center bg-nkz-bg-secondary rounded-lg border-2 border-dashed border-nkz-border">
                <div className="text-center">
                    <MapPin className="w-12 h-12 text-nkz-muted mx-auto mb-3" />
                    <p className="text-nkz-text-secondary font-medium">{t('parcelDetails.select_title')}</p>
                    <p className="text-sm text-nkz-muted mt-1">{t('parcelDetails.select_hint')}</p>
                </div>
            </div>
        );
    }

    return (
        <div className="h-full flex flex-col bg-nkz-surface rounded-lg shadow-sm border border-nkz-border overflow-y-auto">
            {/* Header */}
            <div className="p-4 border-b border-nkz-border bg-nkz-surface-sunken shrink-0">
                <div className="flex items-start justify-between">
                    <div className="flex-1">
                        <h3 className="text-lg font-bold text-nkz-text-primary flex items-center gap-2">
                            <MapPin className="w-5 h-5 text-nkz-success" />
                            {t('parcelDetails.title')}
                        </h3>
                        {/* Nombre del usuario (grande, arriba) */}
                        <p className="text-base font-semibold text-nkz-text-primary mt-1">
                            {parcel.name || parcel.cadastralReference || t('parcelDetails.unnamed')}
                        </p>
                        {/* ID interno (pequeño, abajo) */}
                        <p className="text-xs text-nkz-muted font-mono mt-1 break-all">
                            {parcel.id}
                        </p>
                    </div>
                    <Button variant="ghost"
                        onClick={onClose}
                        className="p-1 text-nkz-muted hover:text-nkz-text-secondary hover:bg-nkz-bg-secondary rounded transition-colors"
                        title={t('close')}
                    >
                        <X className="w-5 h-5" />
                    </Button>
                </div>
            </div>

            {/* Content */}
            <div className="flex-1 p-4 space-y-4">
                {/* Agronomic status */}
                <ParcelAgroStatusDetail parcelId={parcel.id} />

                {/* Per-parcel module activation */}
                <ParcelModulesPanel parcelId={parcel.id} />

                {/* Avisos activos de la parcela (módulo risk) */}
                <ParcelAlertsPanel parcelId={parcel.id} />

                {/* Ubicación */}
                <div className="bg-nkz-success-soft rounded-lg p-4 border border-nkz-success/30">
                    <h4 className="text-sm font-semibold text-nkz-success-strong mb-3 flex items-center gap-2">
                        <Building2 className="w-4 h-4" />
                        {t('parcelDetails.location')}
                    </h4>
                    {loadingLocation ? (
                        <div className="flex items-center gap-2 text-sm text-nkz-text-secondary">
                            <Loader2 className="w-4 h-4 animate-spin" />
                            <span>{t('parcelDetails.loading_location')}</span>
                        </div>
                    ) : locationInfo ? (
                        <div className="space-y-2 text-sm">
                            {locationInfo.municipality && (
                                <div>
                                    <span className="text-nkz-text-secondary">{t('parcelDetails.municipality')}</span>
                                    <span className="ml-2 font-semibold text-nkz-text-primary">{locationInfo.municipality}</span>
                                </div>
                            )}
                            {locationInfo.municipality && locationInfo.population && (
                                <div>
                                    <span className="text-nkz-text-secondary">{t('parcelDetails.population')}</span>
                                    <span className="ml-2 font-semibold text-nkz-text-primary">
                                        {t('parcelDetails.inhabitants', { formatted: locationInfo.population.toLocaleString([language, 'es']) })}
                                    </span>
                                </div>
                            )}
                            {locationInfo.coordinates && (
                                <div>
                                    <span className="text-nkz-text-secondary">{t('parcelDetails.centre_coordinates')}</span>
                                    <div className="mt-1">
                                        <span className="font-mono text-xs font-semibold text-nkz-text-primary block">
                                            Lat: {locationInfo.coordinates.lat.toFixed(6)}
                                        </span>
                                        <span className="font-mono text-xs font-semibold text-nkz-text-primary block">
                                            Lon: {locationInfo.coordinates.lon.toFixed(6)}
                                        </span>
                                    </div>
                                </div>
                            )}
                            {locationInfo.elevation !== undefined && (
                                <div>
                                    <span className="text-nkz-text-secondary">{t('parcelDetails.elevation')}</span>
                                    <span className="ml-2 font-semibold text-nkz-text-primary">
                                        {locationInfo.elevation.toFixed(0)} m
                                    </span>
                                </div>
                            )}
                            {locationInfo.province && (
                                <div>
                                    <span className="text-nkz-text-secondary">{t('parcelDetails.province')}</span>
                                    <span className="ml-2 font-semibold text-nkz-text-primary">{locationInfo.province}</span>
                                </div>
                            )}
                            {locationInfo.autonomousCommunity && (
                                <div>
                                    <span className="text-nkz-text-secondary">{t('parcelDetails.region')}</span>
                                    <span className="ml-2 font-semibold text-nkz-text-primary">{locationInfo.autonomousCommunity}</span>
                                </div>
                            )}
                            {countryLabel(locationInfo.country, language) && (
                                <div>
                                    <span className="text-nkz-text-secondary">{t('parcelDetails.country')}</span>
                                    <span className="ml-2 font-semibold text-nkz-text-primary">{countryLabel(locationInfo.country, language)}</span>
                                </div>
                            )}
                            {!locationInfo.coordinates && !locationInfo.municipality && !locationInfo.province && (
                                <p className="text-nkz-text-secondary italic">{t('parcelDetails.no_location')}</p>
                            )}
                        </div>
                    ) : (
                        <p className="text-nkz-text-secondary italic">{t('parcelDetails.no_location')}</p>
                    )}
                </div>

                {/* Características */}
                <div className="bg-nkz-info-soft rounded-lg p-4 border border-nkz-info/30">
                    <h4 className="text-sm font-semibold text-nkz-info-strong mb-3 flex items-center gap-2">
                        <Ruler className="w-4 h-4" />
                        {t('parcelDetails.features')}
                    </h4>
                    <div className="space-y-2 text-sm">
                        <div>
                            <span className="text-nkz-text-secondary">{t('parcelDetails.area')}</span>
                            <span className="ml-2 font-semibold text-nkz-text-primary">
                                {parcel.area ? `${parcel.area.toFixed(2)} ha` : 'N/A'}
                            </span>
                        </div>
                        {parcel.cropType && (
                            <div>
                                <span className="text-nkz-text-secondary">{t('parcelDetails.crop_type')}</span>
                                <span className="ml-2 font-semibold text-nkz-text-primary">{parcel.cropType}</span>
                            </div>
                        )}
                        <div>
                            <span className="text-nkz-text-secondary">{t('parcelDetails.category')}</span>
                            <span className={`ml-2 px-2 py-1 rounded-full text-xs font-semibold ${parcel.category === 'cadastral'
                                ? 'bg-nkz-info-soft text-nkz-info-strong'
                                : 'bg-nkz-success-soft text-nkz-success-strong'
                                }`}>
                                {parcel.category === 'cadastral' ? t('parcelDetails.category_cadastral') : parcel.category === 'managementZone' ? t('parcelDetails.category_zone') : t('parcelDetails.category_parcel')}
                            </span>
                        </div>
                        {parcel.refParent && (
                            <div>
                                <span className="text-nkz-text-secondary">{t('parcelDetails.parent_parcel')}</span>
                                <span className="ml-2 font-mono text-xs text-nkz-text-primary break-all">{parcel.refParent}</span>
                            </div>
                        )}
                    </div>
                </div>

                {/* Notas */}
                {parcel.notes && (
                    <div className="bg-nkz-warning-soft rounded-lg p-4 border border-nkz-warning/30">
                        <h4 className="text-sm font-semibold text-nkz-warning-strong mb-2 flex items-center gap-2">
                            <FileText className="w-4 h-4" />
                            {t('parcelDetails.notes')}
                        </h4>
                        <p className="text-sm text-nkz-text-secondary">{parcel.notes}</p>
                    </div>
                )}

                {/* Metadata */}
                {parcel.refFarm && (
                    <div className="bg-nkz-bg-secondary rounded-lg p-4 border border-nkz-border">
                        <h4 className="text-sm font-semibold text-nkz-text-primary mb-2 flex items-center gap-2">
                            <Calendar className="w-4 h-4" />
                            {t('parcelDetails.more_info')}
                        </h4>
                        <div className="space-y-1 text-xs text-nkz-text-secondary">
                            <div>
                                <span className="font-medium">{t('parcelDetails.farm')}</span> {parcel.refFarm}
                            </div>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
};

