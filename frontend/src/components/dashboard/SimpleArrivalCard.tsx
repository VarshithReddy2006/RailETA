import type { JourneyPlanResponse } from '../../types/api';
import { formatLocalTime, getLocalTimezoneShort, toEpochMinutes } from '../../utils/timeFormat';

interface SimpleArrivalCardProps {
  data: JourneyPlanResponse;
}

export function SimpleArrivalCard({ data }: SimpleArrivalCardProps) {
  const { arrival, destination_station, sections } = data;
  const tz = getLocalTimezoneShort();

  const schedMin = toEpochMinutes(arrival.scheduled_at);
  const p10Min = toEpochMinutes(arrival.p10);
  const p50Min = toEpochMinutes(arrival.p50);
  const p90Min = toEpochMinutes(arrival.p90);

  const delayMin = Math.max(0, p50Min - schedMin);
  const maxSpan = Math.max(30, p90Min - schedMin + 10);
  const p10Pct = Math.min(100, Math.max(0, ((p10Min - schedMin) / maxSpan) * 100));
  const p50Pct = Math.min(100, Math.max(0, ((p50Min - schedMin) / maxSpan) * 100));
  const p90Pct = Math.min(100, Math.max(0, ((p90Min - schedMin) / maxSpan) * 100));

  const fogStop =
    sections.find((s) => s.fog_level === 'DENSE_FOG') ??
    sections.find((s) => s.fog_level === 'MIST_RISK' || s.is_disrupted);

  const summaryNote = fogStop
    ? `Fog expected near ${fogStop.station_name}${fogStop.crossing_time_ist ? ` around ${fogStop.crossing_time_ist} IST` : ''}.`
    : delayMin > 0
      ? `Running ${delayMin} min behind schedule along the route.`
      : 'Running smoothly along the route.';

  return (
    <section className="bg-white rounded-2xl border border-slate-200 p-5 shadow-xs space-y-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          Expected Arrival at {destination_station}
        </span>
      </div>

      <div className="flex flex-wrap items-baseline gap-3">
        <span className="text-4xl font-extrabold tracking-tight tabular-nums text-slate-900">
          {formatLocalTime(arrival.p50)}
        </span>
        <span className="text-sm font-medium text-slate-500">{tz}</span>
        <span
          className={`text-xs font-bold px-2.5 py-1 rounded-full ${
            delayMin >= 40
              ? 'bg-red-100 text-red-800'
              : delayMin >= 15
                ? 'bg-amber-100 text-amber-900'
                : 'bg-emerald-100 text-emerald-800'
          }`}
        >
          {delayMin > 0 ? `+${delayMin} min late` : 'On Time'}
        </span>
      </div>

      <p className="text-sm text-slate-600">
        Scheduled:{' '}
        <span className="font-medium text-slate-800 tabular-nums">
          {formatLocalTime(arrival.scheduled_at)}
        </span>{' '}
        · Expected between{' '}
        <strong className="text-slate-900 tabular-nums">
          {formatLocalTime(arrival.p10)} – {formatLocalTime(arrival.p90)}
        </strong>
      </p>

      {/* Plain-English Arrival Summary Boxes (Earliest / Expected / Latest) */}
      <div className="grid grid-cols-3 gap-2 pt-0.5">
        <div className="rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-center">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
            Earliest
          </div>
          <div className="text-sm font-bold text-slate-900 tabular-nums">
            {formatLocalTime(arrival.p10)}
          </div>
        </div>
        <div className="rounded-xl border border-blue-200 bg-blue-50/70 px-2.5 py-2 text-center">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-blue-700">
            Expected
          </div>
          <div className="text-sm font-extrabold text-blue-950 tabular-nums">
            {formatLocalTime(arrival.p50)}
          </div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-center">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
            Latest
          </div>
          <div className="text-sm font-bold text-slate-900 tabular-nums">
            {formatLocalTime(arrival.p90)}
          </div>
        </div>
      </div>

      {/* Simple Visual Time Window Bar + 1-line passenger note */}
      <div className="pt-1 space-y-2">
        <div className="relative h-2.5 w-full rounded-full bg-slate-100 overflow-hidden">
          <div
            className="absolute top-0 bottom-0 bg-blue-500 rounded-full"
            style={{
              left: '0%',
              width: `${Math.max(6, p50Pct)}%`,
            }}
          />
          <div
            className="absolute top-0 bottom-0 bg-amber-400/80 rounded-r-full"
            style={{
              left: `${Math.max(0, p50Pct)}%`,
              width: `${Math.max(4, p90Pct - p50Pct)}%`,
            }}
          />
          <div
            className="hidden"
            style={{ left: `${p10Pct}%` }}
          />
        </div>
        <p className="text-xs text-slate-600">{summaryNote}</p>
      </div>
    </section>
  );
}
