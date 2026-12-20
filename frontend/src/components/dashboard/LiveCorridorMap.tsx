import { useEffect, useMemo, useRef, useState } from 'react';
import L from 'leaflet';
import { CloudFog, Pause, Play, RotateCcw } from 'lucide-react';
import { getStationCoords } from '../../data/stationCoords';
import type { JourneyPlanResponse } from '../../types/api';
import { formatLocalTime, formatSignedMinutes } from '../../utils/timeFormat';

interface LiveCorridorMapProps {
  data: JourneyPlanResponse;
}

export function LiveCorridorMap({ data }: LiveCorridorMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const trainMarkerRef = useRef<L.Marker | null>(null);

  const [isPlaying, setIsPlaying] = useState(true);
  const [progress, setProgress] = useState(0.28);

  const points = useMemo(() => {
    return data.sections.map((section, idx) => ({
      section,
      coords:
        section.lat != null && section.lng != null
          ? { lat: section.lat, lng: section.lng }
          : getStationCoords(section.station_code, idx, data.sections.length),
    }));
  }, [data.sections]);

  const hasFog = data.sections.some((s) => s.is_disrupted);

  const currentPosition = useMemo(() => {
    if (points.length === 0) return null;
    if (points.length === 1) {
      return {
        lat: points[0].coords.lat,
        lng: points[0].coords.lng,
        nextStation: points[0].section.station_name,
        nextCode: points[0].section.station_code,
        nextExpected: points[0].section.predicted_p50,
      };
    }
    const scaled = progress * (points.length - 1);
    const idx = Math.min(Math.floor(scaled), points.length - 2);
    const localT = scaled - idx;
    const a = points[idx].coords;
    const b = points[idx + 1].coords;
    return {
      lat: a.lat + (b.lat - a.lat) * localT,
      lng: a.lng + (b.lng - a.lng) * localT,
      nextStation: points[idx + 1].section.station_name,
      nextCode: points[idx + 1].section.station_code,
      nextExpected: points[idx + 1].section.predicted_p50,
    };
  }, [points, progress]);

  useEffect(() => {
    if (!containerRef.current || points.length === 0) return;

    if (mapRef.current) {
      mapRef.current.remove();
      mapRef.current = null;
    }

    const map = L.map(containerRef.current, {
      zoomControl: true,
      scrollWheelZoom: false,
    });
    mapRef.current = map;

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 18,
    }).addTo(map);

    const latLngs: L.LatLngExpression[] = points.map((p) => [p.coords.lat, p.coords.lng]);

    // Full railway track polyline passing through every station on the journey
    L.polyline(latLngs, {
      color: '#0f172a',
      weight: 3.5,
      opacity: 0.85,
    }).addTo(map);

    // Highlight Clear vs Mist vs Dense Fog segments along railway track
    for (let i = 0; i < points.length - 1; i++) {
      const a = points[i].section;
      const b = points[i + 1].section;
      const isDense = a.fog_level === 'DENSE_FOG' || b.fog_level === 'DENSE_FOG';
      const isMist = !isDense && (a.fog_level === 'MIST_RISK' || b.fog_level === 'MIST_RISK' || a.is_disrupted || b.is_disrupted);
      if (isDense || isMist) {
        L.polyline(
          [
            [points[i].coords.lat, points[i].coords.lng],
            [points[i + 1].coords.lat, points[i + 1].coords.lng],
          ],
          {
            color: isDense ? '#dc2626' : '#f59e0b',
            weight: 7,
            opacity: 0.6,
            dashArray: '8 6',
          }
        ).addTo(map);
      }
    }

    // Plot ALL stations present along the passenger's journey
    points.forEach(({ section, coords }, idx) => {
      const isEndpoint = idx === 0 || idx === points.length - 1;
      const isMajor = isEndpoint || section.is_major_stop !== false;
      const isDense = section.fog_level === 'DENSE_FOG';
      const isMist = !isDense && (section.fog_level === 'MIST_RISK' || section.is_disrupted);

      const marker = L.circleMarker([coords.lat, coords.lng], {
        radius: isEndpoint ? 8 : isDense ? 6.5 : isMajor ? 5.5 : 3.5,
        fillColor: isDense ? '#dc2626' : isMist ? '#f59e0b' : isEndpoint ? '#059669' : '#ffffff',
        color: isDense ? '#991b1b' : isMist ? '#b45309' : '#0f172a',
        weight: isMajor ? 2.5 : 1.5,
        fillOpacity: 1,
      }).addTo(map);

      const delayText =
        section.delay_minutes_p50 > 0
          ? `${formatSignedMinutes(section.delay_minutes_p50)} late`
          : 'On time';
      const wxLine =
        section.visibility_km != null
          ? `<div style="margin-top:3px;font-size:11px;color:#334155;">Crossing ${
              section.crossing_time_ist ?? formatLocalTime(section.scheduled_arrival)
            } IST · ${section.visibility_km.toFixed(1)} km vis${
              section.humidity_pct != null ? ` · ${section.humidity_pct}% RH` : ''
            }</div>`
          : '';

      marker.bindPopup(
        `<div style="font-family: Inter, sans-serif; min-width: 175px;">
          <div style="font-weight: 700; font-size: 13px; color: #0f172a;">${section.station_name} (${section.station_code})</div>
          <div style="font-size: 12px; color: #475569; margin-top: 4px;">
            Scheduled: <strong>${formatLocalTime(section.scheduled_arrival)}</strong><br/>
            Expected: <strong>${formatLocalTime(section.predicted_p50)}</strong>
          </div>
          ${wxLine}
          <div style="margin-top: 5px; font-size: 11px; font-weight: 600; color: ${
            section.delay_minutes_p50 > 20 || isDense ? '#b91c1c' : isMist ? '#b45309' : '#047857'
          };">${delayText}</div>
        </div>`
      );
    });

    // Animated Train Marker
    const trainIcon = L.divIcon({
      className: 'raileta-train-marker',
      html: `<div style="
        width: 30px;
        height: 30px;
        border-radius: 9999px;
        background: #0f172a;
        border: 3px solid #ffffff;
        box-shadow: 0 4px 12px rgba(15, 23, 42, 0.35);
        display: flex;
        align-items: center;
        justify-content: center;
        color: #ffffff;
        font-size: 14px;
      ">🚆</div>`,
      iconSize: [30, 30],
      iconAnchor: [15, 15],
    });

    const start = points[0].coords;
    const trainMarker = L.marker([start.lat, start.lng], {
      icon: trainIcon,
      zIndexOffset: 500,
    }).addTo(map);
    trainMarkerRef.current = trainMarker;

    const bounds = L.latLngBounds(latLngs);
    map.fitBounds(bounds, { padding: [36, 36] });
    const resizeTimer = window.setTimeout(() => {
      map.invalidateSize();
    }, 150);

    return () => {
      window.clearTimeout(resizeTimer);
      map.remove();
      mapRef.current = null;
      trainMarkerRef.current = null;
    };
  }, [points]);

  useEffect(() => {
    if (!trainMarkerRef.current || !currentPosition) return;
    trainMarkerRef.current.setLatLng([currentPosition.lat, currentPosition.lng]);
  }, [currentPosition]);

  useEffect(() => {
    if (!isPlaying) return;
    const timer = window.setInterval(() => {
      setProgress((prev) => (prev >= 1 ? 0 : Number((prev + 0.006).toFixed(4))));
    }, 120);
    return () => window.clearInterval(timer);
  }, [isPlaying]);

  return (
    <section className="bg-white rounded-2xl border border-slate-200 overflow-hidden shadow-xs flex flex-col flex-1">
      <div className="px-4 py-3 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 bg-white">
        <div>
          <h2 className="text-sm font-bold text-slate-900">Live Route Map</h2>
          {currentPosition && (
            <p className="text-xs text-slate-600">
              Next: <strong>{currentPosition.nextStation} ({currentPosition.nextCode})</strong> ·
              Expected {formatLocalTime(currentPosition.nextExpected)}
            </p>
          )}
        </div>

        <div className="flex items-center gap-2">
          {hasFog && (
            <span className="inline-flex items-center gap-1 text-[11px] font-semibold px-2.5 py-1 rounded-full bg-amber-50 text-amber-800 border border-amber-200">
              <CloudFog className="h-3.5 w-3.5" />
              Fog Zone
            </span>
          )}
          <span
            className={`text-[11px] font-bold px-2.5 py-1 rounded-full border ${
              data.source.type === 'CROWDSOURCED' ||
              Boolean(data.warnings?.includes('PASSENGER_REPORTED_ANCHOR'))
                ? 'bg-indigo-50 text-indigo-800 border-indigo-200'
                : data.source.type === 'LIVE' || data.scenario_source === 'GEO_WEATHER'
                  ? 'bg-emerald-50 text-emerald-800 border-emerald-200'
                  : 'bg-sky-50 text-sky-900 border-sky-200'
            }`}
          >
            {data.source.type === 'CROWDSOURCED' ||
            Boolean(data.warnings?.includes('PASSENGER_REPORTED_ANCHOR'))
              ? 'CROWDSOURCED (UNVERIFIED)'
              : data.source.type === 'LIVE'
                ? 'LIVE CORRIDOR'
                : data.scenario_source === 'GEO_WEATHER'
                  ? 'OPEN-METEO FORECAST'
                  : 'WEATHER-AWARE ROUTE'}
          </span>
        </div>
      </div>

      <div className="relative h-80 sm:h-[420px] lg:flex-1 lg:min-h-[420px] w-full bg-slate-100">
        <div ref={containerRef} className="h-full w-full z-0" />

        <div className="absolute bottom-3 left-3 z-[400] flex items-center gap-1.5 bg-white/95 backdrop-blur-xs border border-slate-200 rounded-xl px-2.5 py-1.5 shadow-sm">
          <button
            type="button"
            onClick={() => setIsPlaying((p) => !p)}
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-800 hover:text-slate-950 px-1.5 py-0.5 cursor-pointer"
          >
            {isPlaying ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            {isPlaying ? 'Pause Train' : 'Play Train'}
          </button>
          <span className="text-slate-300">|</span>
          <button
            type="button"
            onClick={() => setProgress(0)}
            title="Restart route animation"
            className="inline-flex items-center gap-1 text-xs text-slate-600 hover:text-slate-900 px-1 py-0.5 cursor-pointer"
          >
            <RotateCcw className="h-3 w-3" />
            Restart
          </button>
        </div>
      </div>

      <div className="px-4 py-2 bg-slate-50 border-t border-slate-200 text-[11px] text-slate-500 flex flex-wrap items-center justify-between gap-2">
        <span className="inline-flex flex-wrap items-center gap-3">
          <span>
            Mapped <strong>{points.length} stations</strong>
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-emerald-600" /> Clear Track
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-amber-500" /> Mist
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-red-600" /> Dense Fog Forecast
          </span>
        </span>
        <span className="tabular-nums font-medium text-slate-600">
          Progress: {Math.round(progress * 100)}%
        </span>
      </div>
    </section>
  );
}
