import { useMemo, useState } from 'react';
import { ArrowRightLeft, CalendarClock } from 'lucide-react';
import type { AlternativeService } from '../../types/api';
import { formatLocalTime } from '../../utils/timeFormat';

interface AlternativesCardProps {
  alternatives: AlternativeService[];
}

export function AlternativesCard({ alternatives }: AlternativesCardProps) {
  const [sortMode, setSortMode] = useState<'recommended' | 'chronological'>('recommended');

  const displayed = useMemo(() => {
    if (sortMode === 'recommended') return alternatives;
    return [...alternatives].sort(
      (a, b) => new Date(a.departure_at).getTime() - new Date(b.departure_at).getTime()
    );
  }, [alternatives, sortMode]);

  if (alternatives.length === 0) return null;

  return (
    <section className="bg-emerald-50/70 rounded-2xl border border-emerald-200 p-4 shadow-xs space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ArrowRightLeft className="h-4 w-4 text-emerald-700" />
          <div>
            <h2 className="text-sm font-bold text-emerald-950">Safer Later Trains</h2>
            <p className="text-[11px] text-emerald-800/80">
              {sortMode === 'recommended'
                ? 'Ranked by safe buffer & earliest arrival'
                : 'Sorted by earliest departure time'}
            </p>
          </div>
        </div>
        <div
          role="group"
          aria-label="Sort alternative trains"
          className="inline-flex rounded-lg border border-emerald-200 bg-white p-0.5 text-[11px]"
        >
          <button
            type="button"
            onClick={() => setSortMode('recommended')}
            className={`px-2 py-0.5 rounded-md font-semibold cursor-pointer transition-colors ${
              sortMode === 'recommended'
                ? 'bg-emerald-700 text-white'
                : 'text-emerald-900 hover:bg-emerald-50'
            }`}
          >
            Safest
          </button>
          <button
            type="button"
            onClick={() => setSortMode('chronological')}
            className={`px-2 py-0.5 rounded-md font-semibold cursor-pointer transition-colors ${
              sortMode === 'chronological'
                ? 'bg-emerald-700 text-white'
                : 'text-emerald-900 hover:bg-emerald-50'
            }`}
          >
            Earliest
          </button>
        </div>
      </div>

      {displayed.map((alt, idx) => {
        const isSafe = alt.buffer_after_p90_minutes >= 0;
        return (
          <div
            key={alt.train_id}
            className="rounded-xl bg-white border border-emerald-200 px-3.5 py-2.5 flex items-center justify-between gap-3"
          >
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 flex-wrap">
                <span className="text-sm font-bold text-slate-900">{alt.train_id}</span>
                {sortMode === 'recommended' && idx === 0 && isSafe && (
                  <span className="text-[10px] font-bold px-1.5 py-0.5 rounded-full bg-emerald-100 text-emerald-800">
                    Top Pick
                  </span>
                )}
                <span
                  className={`text-[10px] font-semibold px-1.5 py-0.5 rounded-full tabular-nums ${
                    isSafe
                      ? 'bg-emerald-50 text-emerald-800 border border-emerald-200'
                      : 'bg-amber-50 text-amber-800 border border-amber-200'
                  }`}
                >
                  {isSafe
                    ? `+${alt.buffer_after_p90_minutes}m buffer`
                    : `${alt.buffer_after_p90_minutes}m tight`}
                </span>
              </div>
              <div className="text-xs text-slate-600 truncate">{alt.train_name}</div>
            </div>
            <div className="text-right shrink-0">
              <div className="inline-flex items-center gap-1 text-sm font-bold text-emerald-800 tabular-nums">
                <CalendarClock className="h-3.5 w-3.5" />
                {formatLocalTime(alt.departure_at)}
              </div>
              <div className="text-[11px] text-slate-400">From timetable</div>
            </div>
          </div>
        );
      })}
    </section>
  );
}
