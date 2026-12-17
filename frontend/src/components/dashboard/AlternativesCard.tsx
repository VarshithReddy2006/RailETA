import { ArrowRightLeft, CalendarClock } from 'lucide-react';
import type { AlternativeService } from '../../types/api';
import { formatLocalTime } from '../../utils/timeFormat';

interface AlternativesCardProps {
  alternatives: AlternativeService[];
}

export function AlternativesCard({ alternatives }: AlternativesCardProps) {
  if (alternatives.length === 0) return null;

  return (
    <section className="bg-emerald-50/70 rounded-2xl border border-emerald-200 p-4 shadow-xs space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ArrowRightLeft className="h-4 w-4 text-emerald-700" />
          <h2 className="text-sm font-bold text-emerald-950">Safer Later Train</h2>
        </div>
        <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 border border-emerald-200">
          +{alternatives[0].buffer_after_p90_minutes} min safe buffer
        </span>
      </div>

      {alternatives.map((alt) => (
        <div
          key={alt.train_id}
          className="rounded-xl bg-white border border-emerald-200 px-3.5 py-2.5 flex items-center justify-between gap-3"
        >
          <div>
            <div className="text-sm font-bold text-slate-900">{alt.train_id}</div>
            <div className="text-xs text-slate-600">{alt.train_name}</div>
          </div>
          <div className="text-right shrink-0">
            <div className="inline-flex items-center gap-1 text-sm font-bold text-emerald-800 tabular-nums">
              <CalendarClock className="h-3.5 w-3.5" />
              {formatLocalTime(alt.departure_at)}
            </div>
            <div className="text-[11px] text-slate-400">From timetable</div>
          </div>
        </div>
      ))}
    </section>
  );
}
