import { useEffect, useMemo, useRef, useState } from 'react';
import L from 'leaflet';
import { Layers, Pause, Play } from 'lucide-react';
import type {
  AdminWeatherConfig,
  CongestionHotspotItem,
  FleetTrainStatus,
  NationalFleetTrainItem,
  PaceStatus,
  WeatherZoneItem,
} from '../../types/api';
import { formatLocalTime } from '../../utils/timeFormat';

interface AdminFleetMapProps {
  trains: FleetTrainStatus[];
  nationalTrains?: NationalFleetTrainItem[];
  hotspots?: CongestionHotspotItem[];
  weatherZones?: WeatherZoneItem[];
  weatherMode?: 'LIVE_GRID' | 'ADMIN_OVERRIDE';
  activeTotalCount?: number;
  weather: AdminWeatherConfig;
  selectedTrainId: string | null;
  onSelectTrain: (trainId: string | null) => void;
}

const PACE_COLORS: Record<PaceStatus, { hex: string; label: string; badgeBg: string }> = {
  FAST: { hex: '#16a34a', label: 'Fast', badgeBg: '#dcfce7' },
  NORMAL: { hex: '#16a34a', label: 'Normal', badgeBg: '#dcfce7' },
  SLOW: { hex: '#d97706', label: 'Slow', badgeBg: '#fef3c7' },
  FOG_CRAWL: { hex: '#dc2626', label: 'Fog Crawl', badgeBg: '#fee2e2' },
};

function interpolateTrainPos(
  train: FleetTrainStatus,
  progressPct: number
): {
  lat: number;
  lng: number;
  curCode: string;
  nxtCode: string;
  nxtName: string;
} {
  const secs = train.sections;
  if (secs.length === 0) {
    return {
      lat: train.current_lat,
      lng: train.current_lng,
      curCode: train.current_station_code,
      nxtCode: train.next_station_code,
      nxtName: train.next_station_name,
    };
  }
  if (secs.length === 1) {
    return {
      lat: secs[0].lat ?? train.current_lat,
      lng: secs[0].lng ?? train.current_lng,
      curCode: secs[0].station_code,
      nxtCode: secs[0].station_code,
      nxtName: secs[0].station_name,
    };
  }

  const clamped = Math.max(0, Math.min(99.9, progressPct));
  const scaled = (clamped / 100) * (secs.length - 1);
  const idx = Math.min(Math.floor(scaled), secs.length - 2);
  const localT = scaled - idx;

  const a = secs[idx];
  const b = secs[idx + 1];
  const latA = a.lat ?? train.current_lat;
  const lngA = a.lng ?? train.current_lng;
  const latB = b.lat ?? train.current_lat;
  const lngB = b.lng ?? train.current_lng;

  return {
    lat: latA + (latB - latA) * localT,
    lng: lngA + (lngB - lngA) * localT,
    curCode: a.station_code,
    nxtCode: b.station_code,
    nxtName: b.station_name,
  };
}

export function AdminFleetMap({
  trains,
  nationalTrains = [],
  hotspots = [],
  weatherZones = [],
  weatherMode = 'LIVE_GRID',
  activeTotalCount,
  weather,
  selectedTrainId,
  onSelectTrain,
}: AdminFleetMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const markersRef = useRef<Map<string, L.Marker>>(new Map());

  const [isPlaying, setIsPlaying] = useState(true);
  const [speedMultiplier, setSpeedMultiplier] = useState<1 | 5 | 10>(1);
  const [showFleetLabels, setShowFleetLabels] = useState(true);
  const [progressMap, setProgressMap] = useState<Record<string, number>>({});

  const selectedTrain = useMemo(
    () => trains.find((t) => t.train_id === selectedTrainId) ?? null,
    [trains, selectedTrainId]
  );

  // Initialize progress entries when fleet list changes
  useEffect(() => {
    setProgressMap((prev) => {
      const next: Record<string, number> = { ...prev };
      for (const tr of trains) {
        if (next[tr.train_id] === undefined) {
          next[tr.train_id] = tr.progress_pct;
        }
      }
      return next;
    });
  }, [trains]);

  // Animate all trains simultaneously proportional to each train's speed_kmh
  useEffect(() => {
    if (!isPlaying || trains.length === 0) return;
    const timer = window.setInterval(() => {
      setProgressMap((prev) => {
        const next: Record<string, number> = { ...prev };
        for (const tr of trains) {
          const cur = next[tr.train_id] ?? tr.progress_pct;
          // Higher speed moves faster on map; Fog Crawl moves visibly slower
          const step = (tr.speed_kmh / 180) * 0.45 * speedMultiplier;
          const updated = cur + step;
          next[tr.train_id] = updated >= 99 ? 2 : Number(updated.toFixed(2));
        }
        return next;
      });
    }, 150);
    return () => window.clearInterval(timer);
  }, [isPlaying, speedMultiplier, trains]);

  // Build / rebuild static corridor layers when fleet or selected train changes
  useEffect(() => {
    if (!containerRef.current) return;

    if (mapRef.current) {
      mapRef.current.remove();
      mapRef.current = null;
      markersRef.current.clear();
    }

    const map = L.map(containerRef.current, {
      zoomControl: false,
      scrollWheelZoom: false,
    });
    mapRef.current = map;

    L.control.zoom({ position: 'topright' }).addTo(map);

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 18,
    }).addTo(map);

    const useUnifiedNationalMap = !selectedTrain && nationalTrains.length > 0;
    const visibleTrains = selectedTrain
      ? [selectedTrain]
      : useUnifiedNationalMap
        ? []
        : trains;
    const allCoords: L.LatLngExpression[] = [];
    const labeledStations = new Set<string>();
    const fogPoints: Array<[number, number]> = [];

    for (const tr of visibleTrains) {
      const pts: L.LatLngExpression[] = tr.sections
        .filter((s) => s.lat != null && s.lng != null)
        .map((s) => [s.lat as number, s.lng as number]);

      if (pts.length === 0) continue;
      allCoords.push(...pts);

      const paceHex = PACE_COLORS[tr.pace_status].hex;

      // Corridor track polyline
      L.polyline(pts, {
        color: selectedTrain ? '#0f172a' : paceHex,
        weight: selectedTrain ? 4 : 3,
        opacity: selectedTrain ? 0.9 : 0.78,
      }).addTo(map);

      // Highlight fog-disrupted sections + collect Northern Fog Belt bounds (avoid stretching across all India)
      for (let i = 0; i < tr.sections.length - 1; i++) {
        const a = tr.sections[i];
        const b = tr.sections[i + 1];
        if (a.lat == null || a.lng == null || b.lat == null || b.lng == null) continue;
        if (a.is_disrupted || b.is_disrupted) {
          if (selectedTrain || a.lat >= 22.0 || b.lat >= 22.0) {
            fogPoints.push([a.lat, a.lng], [b.lat, b.lng]);
          }
          L.polyline(
            [
              [a.lat, a.lng],
              [b.lat, b.lng],
            ],
            {
              color: '#f59e0b',
              weight: selectedTrain ? 14 : 10,
              opacity: 0.35,
            }
          ).addTo(map);
        }
      }

      // Plot station pins (full stops in inspector mode; endpoints + major stops in fleet view)
      tr.sections.forEach((st, idx) => {
        if (st.lat == null || st.lng == null) return;
        const isEndpoint = idx === 0 || idx === tr.sections.length - 1;
        if (!selectedTrain && !isEndpoint) return;

        const pin = L.circleMarker([st.lat, st.lng], {
          radius: isEndpoint ? 6 : 4.5,
          fillColor: st.is_disrupted ? '#dc2626' : isEndpoint ? '#0f172a' : '#ffffff',
          color: st.is_disrupted ? '#991b1b' : '#0f172a',
          weight: 2,
          fillOpacity: 1,
        }).addTo(map);

        if (isEndpoint || selectedTrain) {
          const shouldShowTooltip =
            selectedTrain ||
            (!labeledStations.has(st.station_code) &&
              (() => {
                labeledStations.add(st.station_code);
                return true;
              })());
          if (shouldShowTooltip) {
            pin.bindTooltip(
              selectedTrain ? `${st.station_code}` : `${st.station_name.split(' ')[0]}`,
              {
                permanent:
                  isEndpoint || idx % Math.max(1, Math.floor(tr.sections.length / 5)) === 0,
                direction: 'top',
                offset: [0, -6],
                className: 'raileta-station-label',
              }
            );
          }
        }
      });
    }

    // Draw Open-Meteo regional fog zones when national weather grid is present
    if (!selectedTrain && weatherZones.length > 0) {
      for (const z of weatherZones) {
        if (z.preset_id !== 'winter_fog' && z.preset_id !== 'severe_fog') continue;
        const isSevere = z.preset_id === 'severe_fog';
        L.circle([z.lat, z.lng], {
          radius: isSevere ? 165_000 : 125_000,
          color: isSevere ? '#dc2626' : '#d97706',
          weight: 1.2,
          dashArray: '5 4',
          fillColor: isSevere ? '#f97316' : '#fbbf24',
          fillOpacity: 0.14,
        })
          .bindTooltip(`Open-Meteo ${z.zone_name}: ${z.summary}`, { direction: 'top' })
          .addTo(map);
      }
    }

    // Plot unified national scheduled active + custom trains when in National view
    if (useUnifiedNationalMap) {
      for (const nt of nationalTrains) {
        allCoords.push([nt.current_lat, nt.current_lng]);

        const pace = PACE_COLORS[nt.pace_status];
        const markerColor = nt.has_live_checkin
          ? '#2563eb'
          : nt.congestion_severity === 'SEVERE'
            ? '#dc2626'
            : pace.hex;

        if (nt.is_newly_departed) {
          L.circleMarker([nt.current_lat, nt.current_lng], {
            radius: 10,
            color: '#10b981',
            weight: 2,
            fillColor: '#10b981',
            fillOpacity: 0.25,
          }).addTo(map);
        }

        const dot = L.circleMarker([nt.current_lat, nt.current_lng], {
          radius: nt.has_live_checkin || nt.is_custom ? 6.5 : nt.congestion_severity !== 'NONE' ? 5.5 : 4.5,
          fillColor: markerColor,
          color: nt.is_newly_departed ? '#059669' : '#ffffff',
          weight: nt.is_newly_departed ? 2.5 : 1.5,
          fillOpacity: 0.94,
        }).addTo(map);

        const spawnTag = nt.is_newly_departed
          ? `<div style="color:#059669;font-weight:700;margin-top:2px;">NEW DEPARTURE · ${nt.origin_station} @ ${nt.scheduled_departure_hhmm}</div>`
          : '';
        const checkinTag = nt.has_live_checkin
          ? `<div style="color:#2563eb;font-weight:700;margin-top:2px;">Mobile Check-in · ${nt.checkin_station_code}</div>`
          : '';
        const congTag =
          nt.congestion_severity !== 'NONE'
            ? `<div style="color:#dc2626;font-weight:700;">Congestion: ${nt.congestion_severity} (${nt.headway_gap_minutes}m gap)</div>`
            : '';

        dot.bindTooltip(
          `<div style="font-family:Inter,sans-serif;font-size:11px;">
             <strong>${nt.train_id} · ${nt.train_name}</strong><br/>
             ${nt.route_label} · ${nt.speed_kmh} km/h (${nt.days_label})<br/>
             <span>${nt.geo_weather_summary}</span>
             ${spawnTag}${congTag}${checkinTag}
           </div>`,
          { direction: 'top', offset: [0, -6] }
        );
        dot.on('click', () => onSelectTrain(nt.train_id));
      }
    }

    // Draw translucent fog zone only when inspecting a single train or when Manual Override is active
    if (
      fogPoints.length >= 2 &&
      (selectedTrain || weatherMode === 'ADMIN_OVERRIDE') &&
      (weather.preset_id === 'winter_fog' || weather.preset_id === 'severe_fog')
    ) {
      const fogBounds = L.latLngBounds(fogPoints).pad(0.28);
      L.rectangle(fogBounds, {
        color: '#d97706',
        weight: 1.5,
        dashArray: '6 4',
        fillColor: '#fbbf24',
        fillOpacity: 0.14,
      })
        .bindTooltip('Winter Fog Zone', {
          permanent: true,
          direction: 'center',
          className: 'raileta-fog-label',
        })
        .addTo(map);
    }

    // Plot Red Congestion & Headway Conflict Hotspots
    if (!selectedTrain && hotspots.length > 0) {
      hotspots.slice(0, 6).forEach((hs, idx) => {
        const isSevere = hs.severity === 'SEVERE';
        const ring = L.circleMarker([hs.midpoint_lat, hs.midpoint_lng], {
          radius: isSevere ? 13 : 10,
          color: isSevere ? '#dc2626' : '#d97706',
          weight: 2.5,
          fillColor: isSevere ? '#ef4444' : '#f59e0b',
          fillOpacity: 0.28,
        }).addTo(map);

        ring.bindTooltip(
          `<div style="font-family:Inter,sans-serif;font-size:11px;">
             <strong style="color:${isSevere ? '#b91c1c' : '#b45309'};">Congestion Hotspot: ${hs.section_key}</strong><br/>
             ${hs.overlapping_trains} trains within ${hs.min_headway_minutes}m headway (+${hs.cascade_delay_minutes}m cascade)
           </div>`,
          {
            permanent: idx === 0,
            direction: 'bottom',
            offset: [0, 10],
          }
        );
      });
    }

    // Add interactive moving train markers
    visibleTrains.forEach((tr, trainIdx) => {
      const pos = interpolateTrainPos(tr, progressMap[tr.train_id] ?? tr.progress_pct);
      const pace = PACE_COLORS[tr.pace_status];
      const staggerY = !selectedTrain && trainIdx % 2 === 1 ? 10 : -10;
      const pillText = selectedTrain
        ? `<div style="background:#ffffff;border:1px solid #cbd5e1;border-radius:8px;padding:6px 10px;box-shadow:0 6px 16px rgba(15,23,42,0.16);white-space:nowrap;font-family:Inter,sans-serif;">
             <div style="font-size:12px;font-weight:700;color:#0f172a;">${tr.train_id} ${tr.train_name.split(' ')[0]}</div>
             <div style="font-size:11px;font-weight:700;color:${pace.hex};margin-top:1px;">${tr.speed_kmh} km/h (${pace.label}) · +${tr.delay_minutes_p50}m late</div>
             <div style="font-size:10px;color:#475569;">Next: ${pos.nxtName} (${pos.nxtCode})</div>
           </div>`
        : showFleetLabels
          ? `<div style="background:#ffffff;border:1px solid #cbd5e1;border-radius:9999px;padding:2px 7px;box-shadow:0 2px 8px rgba(15,23,42,0.12);white-space:nowrap;font-family:Inter,sans-serif;font-size:10px;font-weight:600;color:#0f172a;transform:translateY(${staggerY}px);">
               ${tr.train_id} · ${tr.speed_kmh} <span style="color:${pace.hex};">${pace.label}</span>
             </div>`
          : '';

      const icon = L.divIcon({
        className: 'raileta-fleet-train',
        html: `<div style="display:flex;align-items:center;gap:5px;transform:translate(-14px,-14px);">
          <div style="width:28px;height:28px;border-radius:9999px;background:${pace.hex};border:2.5px solid #ffffff;box-shadow:0 3px 10px rgba(15,23,42,0.3);display:flex;align-items:center;justify-content:center;color:#ffffff;font-size:13px;flex-shrink:0;">🚆</div>
          ${pillText}
        </div>`,
        iconSize: [28, 28],
        iconAnchor: [14, 14],
      });

      const marker = L.marker([pos.lat, pos.lng], {
        icon,
        zIndexOffset: selectedTrain ? 800 : 500 + trainIdx,
      }).addTo(map);

      if (!selectedTrain && !showFleetLabels) {
        marker.bindTooltip(`${tr.train_id} · ${tr.speed_kmh} km/h (${pace.label})`, {
          direction: 'right',
          offset: [12, 0],
        });
      }

      marker.on('click', () => onSelectTrain(tr.train_id));
      markersRef.current.set(tr.train_id, marker);
    });

    if (allCoords.length > 0) {
      map.fitBounds(L.latLngBounds(allCoords), { padding: [38, 38] });
    } else {
      map.setView([21.1458, 79.0882], 5);
    }

    const resizeTimer = window.setTimeout(() => map.invalidateSize(), 150);

    return () => {
      window.clearTimeout(resizeTimer);
      map.remove();
      mapRef.current = null;
      markersRef.current.clear();
    };
  }, [trains, nationalTrains, hotspots, weatherZones, weatherMode, selectedTrain, weather.preset_id, showFleetLabels, onSelectTrain]);

  // Smoothly update marker positions on each animation tick without rebuilding the map
  useEffect(() => {
    for (const tr of trains) {
      const marker = markersRef.current.get(tr.train_id);
      if (!marker) continue;
      const pct = progressMap[tr.train_id] ?? tr.progress_pct;
      const pos = interpolateTrainPos(tr, pct);
      marker.setLatLng([pos.lat, pos.lng]);
    }
  }, [progressMap, trains]);

  return (
    <section className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden flex flex-col">
      {/* Header matching Reference Image 1 & 2 */}
      <div className="px-4 py-3 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 bg-white">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-bold text-slate-900">
            {selectedTrain
              ? `Live Route Monitoring — ${selectedTrain.train_id} (${selectedTrain.route_label})`
              : 'All-India Live Fog & Fleet Map'}
          </h2>
          {!selectedTrain && nationalTrains.length > 0 && (
            <span className="px-2 py-0.5 rounded-full bg-slate-100 border border-slate-200 text-[10px] font-semibold text-slate-600 tabular-nums">
              Showing {nationalTrains.length} / {activeTotalCount ?? nationalTrains.length} active
            </span>
          )}
          {selectedTrain && (
            <span className="text-[11px] text-slate-500">
              ETA {formatLocalTime(selectedTrain.eta_p50)}
            </span>
          )}
        </div>

        {selectedTrain ? (
          <button
            type="button"
            onClick={() => onSelectTrain(null)}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold cursor-pointer"
          >
            <Layers className="h-3.5 w-3.5" />
            Show All Fleet ({trains.length})
          </button>
        ) : (
          <div className="flex items-center gap-2">
            <span className="text-[11px] text-slate-500 hidden sm:inline">
              Click any moving train to inspect speed &amp; delay
            </span>
            <button
              type="button"
              onClick={() => setShowFleetLabels((v) => !v)}
              className="px-2 py-1 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 text-[11px] font-semibold text-slate-700 cursor-pointer"
            >
              Labels: {showFleetLabels ? 'On' : 'Hover'}
            </button>
          </div>
        )}
      </div>

      {/* Map Canvas */}
      <div className="relative h-[420px] sm:h-[460px] w-full bg-slate-100">
        <div ref={containerRef} className="h-full w-full z-0" />

        {/* Bottom-Left Playback + 1x | 5x | 10x Controls */}
        <div className="absolute bottom-3 left-3 z-[400] flex items-center gap-1.5 bg-white/95 backdrop-blur-xs border border-slate-200 rounded-xl px-2.5 py-1.5 shadow-sm">
          <button
            type="button"
            onClick={() => setIsPlaying((p) => !p)}
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-800 hover:text-slate-950 px-1.5 py-0.5 cursor-pointer"
          >
            {isPlaying ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            Play / Pause
          </button>
          <span className="text-slate-300">|</span>
          {([1, 5, 10] as const).map((mult) => (
            <button
              key={mult}
              type="button"
              onClick={() => setSpeedMultiplier(mult)}
              className={`px-2 py-0.5 rounded-md text-xs font-semibold cursor-pointer transition-colors ${
                speedMultiplier === mult
                  ? 'bg-slate-900 text-white'
                  : 'text-slate-600 hover:bg-slate-100'
              }`}
            >
              {mult}x
            </button>
          ))}
        </div>

        {/* Bottom-Right Speed & Fog/Congestion Legend */}
        <div className="absolute bottom-3 right-3 z-[400] hidden sm:flex items-center gap-3 bg-white/95 backdrop-blur-xs border border-slate-200 rounded-xl px-3 py-1.5 shadow-sm text-[11px] font-semibold text-slate-700">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-600" />
            Fast/Normal
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-500" />
            Mist/Fog Zone
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-red-600" />
            Dense Fog / Hotspot
          </span>
        </div>
      </div>
    </section>
  );
}
