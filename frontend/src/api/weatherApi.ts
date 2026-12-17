import type { ScenarioPresetId } from '../types/api';

export interface LiveWeatherReport {
  summary: string;
  temperatureC: number;
  visibilityMeters: number;
  precipitationMm: number;
  weatherCode: number;
  recommendedPreset: ScenarioPresetId;
  recommendedDelayMinutes: number;
}

// Free, zero-API-key Open-Meteo endpoint for real weather along any Indian railway coordinate
export async function fetchLiveCorridorWeather(
  lat: number,
  lng: number
): Promise<LiveWeatherReport> {
  const url = `https://api.open-meteo.com/v1/forecast?latitude=${lat.toFixed(4)}&longitude=${lng.toFixed(4)}&current=temperature_2m,precipitation,weather_code,visibility`;
  const res = await fetch(url);
  if (!res.ok) {
    throw new Error(`Open-Meteo weather request failed (${res.status}).`);
  }

  const json = (await res.json()) as {
    current?: {
      temperature_2m?: number;
      precipitation?: number;
      weather_code?: number;
      visibility?: number;
    };
  };

  const temp = json.current?.temperature_2m ?? 25;
  const precip = json.current?.precipitation ?? 0;
  const code = json.current?.weather_code ?? 0;
  const vis = json.current?.visibility ?? 10000;

  let recommendedPreset: ScenarioPresetId = 'clear';
  let recommendedDelayMinutes = 0;
  let conditionLabel = 'Clear sky';

  // WMO weather codes: 45/48 = Fog, 51..67 = Drizzle/Rain, 80..99 = Heavy showers/Storm
  if (code === 45 || code === 48 || vis < 800) {
    recommendedPreset = 'severe_fog';
    recommendedDelayMinutes = 55;
    conditionLabel = 'Dense fog / low visibility';
  } else if (vis < 2500) {
    recommendedPreset = 'winter_fog';
    recommendedDelayMinutes = 30;
    conditionLabel = 'Moderate fog / mist';
  } else if (precip >= 2 || code >= 61) {
    recommendedPreset = 'moderate_delay';
    recommendedDelayMinutes = 20;
    conditionLabel = 'Rain / wet track caution';
  }

  return {
    summary: `${conditionLabel} · ${Math.round(temp)}°C · Visibility ${(vis / 1000).toFixed(1)} km`,
    temperatureC: temp,
    visibilityMeters: vis,
    precipitationMm: precip,
    weatherCode: code,
    recommendedPreset,
    recommendedDelayMinutes,
  };
}
