import { getCachedStationCoords } from './indiaRailData';

export interface LatLng {
  lat: number;
  lng: number;
}

export const STATION_COORDS: Record<string, LatLng> = {
  HYB: { lat: 17.3924, lng: 78.4673 },
  SC: { lat: 17.4344, lng: 78.5013 },
  KZJ: { lat: 17.9784, lng: 79.5122 },
  WL: { lat: 17.9689, lng: 79.613 },
  BZA: { lat: 16.5186, lng: 80.6199 },
  RJY: { lat: 16.9891, lng: 81.7873 },
  VSKP: { lat: 17.7219, lng: 83.2896 },
};

export function getStationCoords(code: string, index: number, total: number): LatLng {
  const normalized = code.trim().toUpperCase();
  const fromDataset = getCachedStationCoords(normalized);
  if (fromDataset) return fromDataset;

  if (STATION_COORDS[normalized]) {
    return STATION_COORDS[normalized];
  }

  const t = total > 1 ? index / (total - 1) : 0;
  return {
    lat: 17.3924 + (17.7219 - 17.3924) * t,
    lng: 78.4673 + (83.2896 - 78.4673) * t,
  };
}
