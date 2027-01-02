/**
 * What the weather figures are called. This is the ONE place to change when the
 * weather service starts writing the current hour: then every name is the plain one.
 *
 * Until then the figures it computes for a place are not those of this moment:
 * temperature and humidity are means of the day, and wind is the forecast for 23:00.
 * A figure measured by a sensor, or of unknown origin, keeps its plain name.
 */
type Figure = 'temperature' | 'humidity' | 'wind';
type Translate = (key: string) => string;

const COMPUTED_NAME: Record<Figure, string> = {
  temperature: 'weather.temperature_day_mean',
  humidity: 'weather.humidity_day_mean',
  wind: 'weather.wind_forecast_23h',
};

/** `OPEN-METEO` in a reading; `WEATHER-OBS` and `WEATHER-MAP` per figure in the agronomic status. */
const COMPUTED_SOURCES: readonly unknown[] = ['OPEN-METEO', 'WEATHER-OBS', 'WEATHER-MAP'];

export const isComputedSource = (source: unknown): boolean => COMPUTED_SOURCES.includes(source);

/** The weather service names the station it computes for a parcel «…:WeatherObserved:<tenant>:parcel-<id>». */
export const isComputedStation = (id: unknown): boolean =>
  typeof id === 'string' && /:WeatherObserved:.*:parcel-[^:]+$/.test(id);

/** `plainKey`: the name when it is not computed; a colon it ends in is kept. */
export function figureName(t: Translate, figure: Figure, computed: boolean, plainKey = `weather.${figure}`): string {
  const plain = t(plainKey);
  return computed ? t(COMPUTED_NAME[figure]) + (/\s*:$/.exec(plain)?.[0] ?? '') : plain;
}

/** Title over the latest figures of an entity; `plainKey` for those that are measured. */
export const latestTitle = (t: Translate, computed: boolean, plainKey: string): string =>
  t(computed ? 'weather.day_figures' : plainKey);
