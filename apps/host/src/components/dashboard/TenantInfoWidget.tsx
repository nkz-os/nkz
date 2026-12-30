import React, { useState, useEffect } from 'react';
import { useAuth } from '@/context/KeycloakAuthContext';
import { Button } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { Clock, Cloud, CloudRain, Wind } from 'lucide-react';
import type { CurrentConditions } from '@/components/WeatherWidget';

/** Shown in place of a value the observation does not carry. */
const NO_VALUE = '—';

interface ForecastDay {
    date: string;
    dayName: string;
    tempMin: number;
    tempMax: number;
    condition: string;
    precipitation: number;
}

interface TenantInfoWidgetProps {
    /** The conditions the weather card of the same page is showing; this header never asks for its own. */
    weather: CurrentConditions;
    /** Asks the weather card to load again. */
    onRetryWeather: () => void;
}

export const TenantInfoWidget: React.FC<TenantInfoWidgetProps> = ({ weather, onRetryWeather }) => {
    const { user, tenantName } = useAuth();
    const { t, language } = useI18n();
    // Browsers without data for the page language (Basque, in Chrome) fall back to Spanish, not to the browser default.
    const dateLocales = [language, 'es'];
    // The role shown is the highest one the user knows by name, never an internal role id.
    const knownRole = ['PlatformAdmin', 'TenantAdmin', 'TechnicalConsultant', 'Farmer'].find((r) => user?.roles?.includes(r));
    const [time, setTime] = useState(new Date());
    const [forecast, _setForecast] = useState<ForecastDay[]>([]);
    const loading = weather.state === 'loading';

    useEffect(() => {
        const timer = setInterval(() => setTime(new Date()), 1000);
        return () => clearInterval(timer);
    }, []);

    // Rain is the only sky state an observation states; anything else gets a neutral icon.
    const getWeatherIcon = (condition: string, size: string = "w-8 h-8") =>
        condition === 'rain'
            ? <CloudRain className={`${size} text-nkz-info-strong`} />
            : <Cloud className={`${size} text-nkz-muted`} />;

    return (
        <div className="bg-nkz-surface rounded-2xl shadow-lg p-6 mb-8">
            <div className="flex flex-col md:flex-row justify-between items-center gap-6">
                {/* User Info */}
                <div className="flex-1">
                    <h1 className="text-3xl font-bold text-nkz-text-primary mb-2">
                        👋 {t('dashboard.welcome', { name: user?.name || 'User' })}
                    </h1>
                    <div className="flex items-center gap-4 text-nkz-text-secondary">
                        <span className="flex items-center gap-1 bg-nkz-info-soft text-nkz-info-strong px-3 py-1 rounded-full text-sm font-medium">
                            {tenantName || user?.tenant || t('dashboard.tenant_info.tenant_label')}
                        </span>
                        <span className="flex items-center gap-1 bg-nkz-accent-soft text-nkz-accent-strong px-3 py-1 rounded-full text-sm font-medium">
                            {knownRole ? t(`dashboard.tenant_info.role.${knownRole}`) : t('dashboard.tenant_info.role_label_user')}
                        </span>
                    </div>
                </div>

                {/* Time & Weather */}
                <div className="flex items-center gap-8">
                    {/* Time */}
                    <div className="text-right hidden md:block">
                        <div className="text-3xl font-bold text-nkz-text-primary font-mono">
                            {time.toLocaleTimeString(dateLocales, { hour: '2-digit', minute: '2-digit' })}
                        </div>
                        <div className="text-nkz-muted flex items-center justify-end gap-1">
                            <Clock className="w-4 h-4" />
                            {time.toLocaleDateString(dateLocales, { weekday: 'long', day: 'numeric', month: 'long' })}
                        </div>
                    </div>

                    {/* Weather Divider */}
                    <div className="h-12 w-px bg-nkz-border hidden md:block"></div>

                    {/* Weather */}
                    <div className="min-w-[140px]">
                        {loading ? (
                            <div className="animate-pulse flex gap-3">
                                <div className="w-10 h-10 bg-nkz-surface-sunken rounded-full"></div>
                                <div className="space-y-2">
                                    <div className="w-16 h-4 bg-nkz-surface-sunken rounded"></div>
                                    <div className="w-12 h-3 bg-nkz-surface-sunken rounded"></div>
                                </div>
                            </div>
                        ) : weather.state === 'ready' ? (
                            <div className="flex items-center gap-3">
                                {getWeatherIcon(weather.precipMm !== null && weather.precipMm > 0 ? 'rain' : 'unknown')}
                                <div>
                                    <div className="text-2xl font-bold text-nkz-text-primary">
                                        {weather.tempC !== null ? `${weather.tempC.toFixed(1)}°C` : NO_VALUE}
                                    </div>
                                        <div className="text-xs text-nkz-muted flex items-center gap-2">
                                        <span className="flex items-center gap-1">
                                            <Wind className="w-3 h-3" /> {weather.windKmh !== null ? `${weather.windKmh} ${t('dashboard.tenant_info.wind_unit')}` : NO_VALUE}
                                        </span>
                                    </div>
                                </div>
                            </div>
                        ) : weather.state === 'failed' ? (
                            <div role="alert" className="text-sm text-nkz-text-secondary">
                                <p className="mb-1">{t('dashboard.weather_load_failed')}</p>
                                <Button variant="secondary" size="sm" onClick={onRetryWeather}>{t('retry')}</Button>
                            </div>
                        ) : (
                            <div className="text-sm text-nkz-muted italic">
                                {t('dashboard.configure_parcel_weather')}
                            </div>
                        )}
                    </div>
                </div>
            </div>

            {/* Forecast Section */}
            {!loading && forecast.length > 0 && (
                <div className="mt-6 pt-6 border-t border-nkz-border">
                    <h3 className="text-sm font-semibold text-nkz-muted mb-4 uppercase tracking-wider">{t('dashboard.five_day_forecast')}</h3>
                    <div className="grid grid-cols-5 gap-4">
                        {forecast.map((day) => (
                            <div key={day.date} className="text-center p-2 rounded-lg hover:bg-nkz-bg-secondary transition">
                                <p className="text-xs text-nkz-muted mb-2 capitalize">{day.dayName}</p>
                                <div className="flex justify-center mb-2">
                                    {getWeatherIcon(day.condition, "w-6 h-6")}
                                </div>
                                <p className="text-sm font-medium text-nkz-text-primary">
                                    {Math.round(day.tempMax)}° <span className="text-nkz-muted text-xs">/ {Math.round(day.tempMin)}°</span>
                                </p>
                            </div>
                        ))}
                    </div>
                </div>
            )}
        </div>
    );
};
