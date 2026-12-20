import { CloudFog, Droplets, Eye, Sun } from 'lucide-react';
import type { StationPropagation } from '../../types/api';
import { formatLocalTime } from '../../utils/timeFormat';

interface CrossingWeatherStripProps {
  sections: StationPropagation[];
}

export function CrossingWeatherStrip({ sections }: CrossingWeatherStripProps) {
  if (sections.length === 0) return null;

  // Identify peak fog / lowest visibility stop along the journey
  let peakIdx = 0;
  let worstRank = -1;
  sections.forEach((s, idx) => {
    const levelScore =
      s.fog_level === 'DENSE_FOG' ? 2000 : s.fog_level === 'MIST_RISK' ? 1000 : 0;
    const visPenalty = s.visibility_km != null ? Math.round((15 - s.visibility_km) * 20) : 0;
    const rank = levelScore + visPenalty;
    if (rank > worstRank) {
      worstRank = rank;
      peakIdx = idx;
    }
  });

  // Sample up to 7 evenly spaced stops, always keeping origin, peak fog stop, and destination
  let displayIndices: number[];
  if (sections.length <= 7) {
    displayIndices = sections.map((_, i) => i);
  } else {
    const chosen = new Set<number>([0, peakIdx, sections.length - 1]);
    for (let k = 1; k <= 4; k++) {
      chosen.add(Math.round((k * (sections.length - 1)) / 5));
    }
    displayIndices = Array.from(chosen).sort((a, b) => a - b);
  }

  return (
    <section className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-xs font-bold uppercase tracking-wider text-slate-500">
            Station Crossing-Hour Fog &amp; Visibility Forecast
          </h2>
          <p className="text-[11px] text-slate-500">
            Hourly Open-Meteo conditions sampled at the exact time your train crosses each stop
          </p>
        </div>
        <span className="text-[11px] font-medium px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-700">
          {sections.length} route stops evaluated
        </span>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-7 gap-2.5">
        {displayIndices.map((idx) => {
          const st = sections[idx];
          const isPeak = idx === peakIdx && st.fog_level && st.fog_level !== 'CLEAR';
          const isDense = st.fog_level === 'DENSE_FOG';
          const isMist = st.fog_level === 'MIST_RISK';
          const crossingTime = st.crossing_time_ist || formatLocalTime(st.scheduled_arrival);
          const visText = st.visibility_km != null ? `${st.visibility_km.toFixed(1)} km` : '—';
          const humText = st.humidity_pct != null ? `${st.humidity_pct}% RH` : '—';

          return (
            <div
              key={`${st.station_code}-${idx}`}
              className={`rounded-xl border p-2.5 flex flex-col justify-between gap-1.5 transition-colors ${
                isDense
                  ? 'bg-red-50/80 border-red-300'
                  : isMist
                    ? 'bg-amber-50/80 border-amber-300'
                    : 'bg-slate-50/70 border-slate-200'
              } ${isPeak ? 'ring-2 ring-amber-500/70' : ''}`}
            >
              <div className="flex items-start justify-between gap-1">
                <div className="min-w-0">
                  <div className="text-xs font-extrabold text-slate-900 truncate">
                    {st.station_code}
                  </div>
                  <div className="text-[10px] text-slate-500 truncate">{st.station_name}</div>
                </div>
                {isDense ? (
                  <CloudFog className="h-3.5 w-3.5 text-red-600 shrink-0" />
                ) : isMist ? (
                  <CloudFog className="h-3.5 w-3.5 text-amber-600 shrink-0" />
                ) : (
                  <Sun className="h-3.5 w-3.5 text-emerald-600 shrink-0" />
                )}
              </div>

              <div className="text-[11px] font-semibold text-slate-700 tabular-nums">
                {crossingTime} IST
              </div>

              <div className="flex items-center justify-between text-[10px] text-slate-600 tabular-nums">
                <span className="inline-flex items-center gap-0.5">
                  <Eye className="h-2.5 w-2.5" />
                  {visText}
                </span>
                <span className="inline-flex items-center gap-0.5">
                  <Droplets className="h-2.5 w-2.5" />
                  {humText}
                </span>
              </div>

              <div>
                {isPeak ? (
                  <span
                    className={`inline-block text-[9px] font-extrabold uppercase tracking-wide px-1.5 py-0.5 rounded ${
                      isDense ? 'bg-red-600 text-white' : 'bg-amber-500 text-white'
                    }`}
                  >
                    Peak Fog Risk
                  </span>
                ) : (
                  <span
                    className={`inline-block text-[10px] font-semibold ${
                      isDense ? 'text-red-700' : isMist ? 'text-amber-800' : 'text-emerald-700'
                    }`}
                  >
                    {isDense ? 'Dense Fog' : isMist ? 'Mist Risk' : 'Clear'}
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
