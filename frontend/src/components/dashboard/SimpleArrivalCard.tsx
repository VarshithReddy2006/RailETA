import { Clock } from 'lucide-react';
import type { JourneyPlanResponse } from '../../types/api';
import { formatLocalTime, getLocalTimezoneShort, toEpochMinutes } from '../../utils/timeFormat';
import { ProvenanceBadge } from '../common/ProvenanceBadge';

interface SimpleArrivalCardProps {
  data: JourneyPlanResponse;
}

export function SimpleArrivalCard({ data }: SimpleArrivalCardProps) {
  const { arrival, source, destination_station, warnings } = data;
  const tz = getLocalTimezoneShort();
  const isCrowdsourced =
    source.type === 'CROWDSOURCED' || Boolean(warnings?.includes('PASSENGER_REPORTED_ANCHOR'));

  const schedMin = toEpochMinutes(arrival.scheduled_at);
  const p10Min = toEpochMinutes(arrival.p10);
  const p50Min = toEpochMinutes(arrival.p50);
  const p90Min = toEpochMinutes(arrival.p90);

  const delayMin = Math.max(0, p50Min - schedMin);
  const maxSpan = Math.max(30, p90Min - schedMin + 10);
  const p10Pct = Math.min(100, Math.max(0, ((p10Min - schedMin) / maxSpan) * 100));
  const p50Pct = Math.min(100, Math.max(0, ((p50Min - schedMin) / maxSpan) * 100));
  const p90Pct = Math.min(100, Math.max(0, ((p90Min - schedMin) / maxSpan) * 100));

  return (
    <section className="bg-white rounded-2xl border border-slate-200 p-5 shadow-xs space-y-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          Expected Arrival at {destination_station}
        </span>
        <ProvenanceBadge sourceType={isCrowdsourced ? 'CROWDSOURCED' : source.type} compact />
      </div>
      {isCrowdsourced && (
        <p className="text-[11px] font-medium text-indigo-800 bg-indigo-50 border border-indigo-200 rounded-lg px-2.5 py-1.5">
          Based on a passenger check-in; verify with NTES or 139.
        </p>
      )}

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
        Expected window between{' '}
        <strong className="text-slate-900 tabular-nums">
          {formatLocalTime(arrival.p10)} – {formatLocalTime(arrival.p90)}
        </strong>{' '}
        <span className="text-slate-500">
          (Scheduled: {formatLocalTime(arrival.scheduled_at)})
        </span>
      </p>

      {/* Plain-English Arrival Summary Boxes (Earliest / Expected / Worst Case) */}
      <div className="grid grid-cols-3 gap-2 pt-0.5">
        <div className="rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-center">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
            Earliest
          </div>
          <div className="text-sm font-bold text-slate-900 tabular-nums">
            {formatLocalTime(arrival.p10)}
          </div>
        </div>
        <div className="rounded-xl border border-slate-900/15 bg-slate-900/5 px-2.5 py-2 text-center">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-700">
            Expected
          </div>
          <div className="text-sm font-extrabold text-slate-950 tabular-nums">
            {formatLocalTime(arrival.p50)}
          </div>
        </div>
        <div className="rounded-xl border border-amber-200 bg-amber-50/70 px-2.5 py-2 text-center">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-amber-800">
            Worst Case
          </div>
          <div className="text-sm font-bold text-amber-950 tabular-nums">
            {formatLocalTime(arrival.p90)}
          </div>
        </div>
      </div>

      {/* Simple Visual Time Window Bar (No confusing graph axes) */}
      <div className="pt-1 space-y-1.5">
        <div className="relative h-3 w-full rounded-full bg-slate-100 overflow-hidden">
          <div
            className="absolute top-0 bottom-0 bg-amber-300/70 rounded-full"
            style={{
              left: `${p10Pct}%`,
              width: `${Math.max(4, p90Pct - p10Pct)}%`,
            }}
          />
          <div
            className="absolute top-0 bottom-0 w-1.5 bg-slate-900 rounded-full"
            style={{ left: `calc(${p50Pct}% - 3px)` }}
          />
        </div>
        <div className="flex items-center justify-between text-[11px] text-slate-500 tabular-nums">
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3 w-3" />
            Scheduled {formatLocalTime(arrival.scheduled_at)}
          </span>
          <span>Worst case fog {formatLocalTime(arrival.p90)}</span>
        </div>
      </div>
    </section>
  );
}
