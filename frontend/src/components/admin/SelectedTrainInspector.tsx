import { ArrowLeft, CloudFog, Clock, Gauge, Trash2 } from 'lucide-react';
import type { AdminWeatherConfig, FleetTrainStatus, PaceStatus, RiskBand } from '../../types/api';
import { formatLocalTime, formatSignedMinutes } from '../../utils/timeFormat';

interface SelectedTrainInspectorProps {
  train: FleetTrainStatus;
  weather: AdminWeatherConfig;
  onClose: () => void;
  onDeleteCustomTrain?: (trainId: string) => Promise<void>;
}

const PACE_BADGE: Record<PaceStatus, { label: string; cls: string; bar: string }> = {
  FAST: { label: 'FAST', cls: 'bg-emerald-600 text-white', bar: 'bg-emerald-600' },
  NORMAL: { label: 'NORMAL', cls: 'bg-emerald-600 text-white', bar: 'bg-emerald-600' },
  SLOW: { label: 'SLOW', cls: 'bg-amber-500 text-white', bar: 'bg-amber-500' },
  FOG_CRAWL: { label: 'FOG CRAWL', cls: 'bg-red-600 text-white', bar: 'bg-red-600' },
};

const RISK_BADGE: Record<RiskBand, { label: string; cls: string }> = {
  SAFE: { label: 'SAFE', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  AT_RISK: { label: 'AT RISK', cls: 'bg-amber-100 text-amber-900 border-amber-300' },
  HIGH_RISK: { label: 'HIGH RISK', cls: 'bg-red-100 text-red-800 border-red-200' },
  DEPARTED: { label: 'DEPARTED', cls: 'bg-slate-200 text-slate-700 border-slate-300' },
};

export function SelectedTrainInspector({
  train,
  weather,
  onClose,
  onDeleteCustomTrain,
}: SelectedTrainInspectorProps) {
  const pace = PACE_BADGE[train.pace_status];
  const risk = RISK_BADGE[train.risk_band];
  const maxSpeed = Math.max(100, train.scheduled_speed_kmh, train.speed_kmh);
  const currentPct = Math.min(100, Math.round((train.speed_kmh / maxSpeed) * 100));
  const schedPct = Math.min(100, Math.round((train.scheduled_speed_kmh / maxSpeed) * 100));

  return (
    <aside className="bg-white rounded-2xl border border-slate-200 shadow-xs p-5 space-y-4">
      <div className="flex items-center justify-between gap-2 pb-2 border-b border-slate-100">
        <button
          type="button"
          onClick={onClose}
          className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-600 hover:text-slate-900 cursor-pointer"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Weather &amp; Corridor Broadcast
        </button>

        {train.is_custom && onDeleteCustomTrain && (
          <button
            type="button"
            onClick={() => void onDeleteCustomTrain(train.train_id)}
            className="inline-flex items-center gap-1 text-[11px] font-semibold text-red-600 hover:text-red-800 cursor-pointer"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Remove
          </button>
        )}
      </div>

      {/* Header */}
      <div className="space-y-1.5">
        <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
          Selected Train Inspector — {train.train_id}
        </div>
        <h3 className="text-lg font-extrabold text-slate-900 tracking-tight">
          {train.train_id} · {train.route_label}
        </h3>
        <p className="text-xs text-slate-600">{train.train_name}</p>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold ${pace.cls}`}>
            {pace.label} ({train.speed_kmh} km/h)
          </span>
          <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${risk.cls}`}>
            {risk.label}
          </span>
        </div>

        <div className="text-[11px] text-slate-500 pt-0.5">
          Type: <strong className="text-slate-700">{train.train_type}</strong> · Segment:{' '}
          <strong className="text-slate-700">{train.current_segment}</strong>
        </div>
      </div>

      {/* Speed Comparison Card */}
      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2.5">
        <div className="flex items-center gap-1.5 text-xs font-bold text-slate-900">
          <Gauge className="h-3.5 w-3.5 text-slate-600" />
          Speed Comparison
        </div>

        <div className="space-y-1">
          <div className="flex justify-between text-xs">
            <span className="text-slate-600">Current Speed:</span>
            <span className="font-bold tabular-nums text-slate-900">{train.speed_kmh} km/h</span>
          </div>
          <div className="h-2 rounded-full bg-slate-200 overflow-hidden">
            <div className={`h-full rounded-full ${pace.bar}`} style={{ width: `${currentPct}%` }} />
          </div>
        </div>

        <div className="space-y-1">
          <div className="flex justify-between text-xs">
            <span className="text-slate-600">Scheduled Speed:</span>
            <span className="font-bold tabular-nums text-slate-800">
              {train.scheduled_speed_kmh} km/h
            </span>
          </div>
          <div className="h-2 rounded-full bg-slate-200 overflow-hidden">
            <div className="h-full rounded-full bg-slate-800" style={{ width: `${schedPct}%` }} />
          </div>
        </div>

        <p className="text-[11px] text-slate-500 flex items-center gap-1">
          <CloudFog className="h-3.5 w-3.5 text-amber-600 shrink-0" />
          {train.speed_delta_pct < 0
            ? `${train.speed_delta_pct}% pace (${train.drivers[0]?.impact_label ?? `${weather.visibility_km.toFixed(1)} km vis`})`
            : `Running at scheduled speed (${train.drivers[0]?.impact_label ?? 'Clear'})`}
        </p>
      </div>

      {/* ETA Forecast Quantiles */}
      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2">
        <div className="flex items-center gap-1.5 text-xs font-bold text-slate-900">
          <Clock className="h-3.5 w-3.5 text-slate-600" />
          ETA Forecast Quantiles ({train.destination_station})
        </div>
        <div className="grid grid-cols-4 gap-2 text-center tabular-nums">
          <div className="rounded-lg bg-white border border-slate-200 p-1.5">
            <div className="text-[10px] text-slate-500">Scheduled</div>
            <div className="text-xs font-bold text-slate-700">
              {formatLocalTime(train.scheduled_arrival)}
            </div>
          </div>
          <div className="rounded-lg bg-white border border-slate-200 p-1.5">
            <div className="text-[10px] text-slate-500">P10</div>
            <div className="text-xs font-bold text-sky-800">{formatLocalTime(train.eta_p10)}</div>
          </div>
          <div className="rounded-lg bg-slate-900 text-white p-1.5">
            <div className="text-[10px] text-slate-300">P50</div>
            <div className="text-xs font-bold">{formatLocalTime(train.eta_p50)}</div>
          </div>
          <div className="rounded-lg bg-white border border-slate-200 p-1.5">
            <div className="text-[10px] text-slate-500">P90</div>
            <div className="text-xs font-bold text-amber-800">{formatLocalTime(train.eta_p90)}</div>
          </div>
        </div>
      </div>

      {/* Key Weather & Delay Drivers */}
      <div className="space-y-2">
        <div className="text-xs font-bold text-slate-900">Key Weather &amp; Delay Drivers</div>
        <div className="grid grid-cols-1 gap-1.5">
          {train.drivers.slice(0, 3).map((d) => (
            <div
              key={d.factor}
              className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 flex items-center justify-between gap-2 text-xs"
            >
              <span className="font-medium text-slate-800 truncate">{d.factor}</span>
              <span className="font-bold tabular-nums text-slate-900 shrink-0">
                {d.impact_label}
              </span>
            </div>
          ))}
        </div>
      </div>

      {/* Station-by-Station Scroll List */}
      <div className="space-y-1.5">
        <div className="text-xs font-bold text-slate-900">
          Station-by-Station Stops ({train.sections.length})
        </div>
        <div className="max-h-44 overflow-y-auto rounded-xl border border-slate-200 divide-y divide-slate-100 text-[11px]">
          {train.sections.map((st) => (
            <div
              key={st.station_code}
              className={`px-3 py-2 flex items-center justify-between gap-2 tabular-nums ${
                st.is_disrupted ? 'bg-amber-50/50' : ''
              }`}
            >
              <div className="flex items-center gap-2 min-w-0">
                <span
                  className={`h-2 w-2 rounded-full shrink-0 ${
                    st.station_code === train.next_station_code
                      ? 'bg-red-600'
                      : st.is_disrupted
                        ? 'bg-amber-500'
                        : 'bg-slate-400'
                  }`}
                />
                <span className="font-bold text-slate-900">{st.station_code}</span>
                <span className="text-slate-500 truncate">{st.station_name}</span>
              </div>
              <div className="text-right shrink-0">
                <span className="font-semibold text-slate-900">
                  {formatLocalTime(st.predicted_p50)}
                </span>{' '}
                <span className={st.delay_minutes_p50 > 20 ? 'text-red-700 font-semibold' : 'text-slate-500'}>
                  ({formatSignedMinutes(st.delay_minutes_p50)})
                </span>
              </div>
            </div>
          ))}
        </div>
      </div>
    </aside>
  );
}
