import { Clock, FastForward, Pause, Play } from 'lucide-react';
import type { HourlyScheduleBucket, LifecycleEventItem } from '../../types/api';

export type TimePreset = 'live' | '+15m' | '+3h' | '+6h' | 'tomorrow_0730';

interface ScheduleTimeBarProps {
  weekday: string;
  referenceTimeIso: string;
  departingThisHour: number;
  buckets: HourlyScheduleBucket[];
  lifecycleEvents?: LifecycleEventItem[];
  newlyDepartedCount?: number;
  recentlyCompletedCount?: number;
  activePreset: TimePreset;
  onSelectPreset: (preset: TimePreset) => void;
  isAutoAdvancing: boolean;
  onToggleAutoAdvance: () => void;
}

function formatIstHm(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return '--:-- IST';
  const ist = new Date(dt.getTime() + 330 * 60_000);
  const hh = String(ist.getUTCHours()).padStart(2, '0');
  const mm = String(ist.getUTCMinutes()).padStart(2, '0');
  return `${hh}:${mm} IST`;
}

function getIstHour(iso: string): number {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return 0;
  return new Date(dt.getTime() + 330 * 60_000).getUTCHours();
}

export function ScheduleTimeBar({
  weekday,
  referenceTimeIso,
  departingThisHour,
  buckets,
  lifecycleEvents = [],
  newlyDepartedCount = 0,
  recentlyCompletedCount = 0,
  activePreset,
  onSelectPreset,
  isAutoAdvancing,
  onToggleAutoAdvance,
}: ScheduleTimeBarProps) {
  const maxDep = Math.max(1, ...buckets.map((b) => b.departing_count));
  const curHour = getIstHour(referenceTimeIso);

  const presets: Array<{ id: TimePreset; label: string }> = [
    { id: 'live', label: 'Live IST' },
    { id: '+15m', label: '+15m' },
    { id: '+3h', label: '+3h' },
    { id: '+6h', label: '+6h' },
    { id: 'tomorrow_0730', label: 'Next Day 07:30' },
  ];

  const spawnedSample = lifecycleEvents.find((e) => e.event === 'SPAWNED');
  const completedSample = lifecycleEvents.find((e) => e.event === 'COMPLETED');

  return (
    <div className="bg-white rounded-2xl border border-slate-200 px-4 py-2.5 shadow-xs space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {/* Left: IST Clock + Weekday + Time Scrubber + Fast-Forward Play */}
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="inline-flex items-center gap-2 text-xs font-semibold text-slate-800">
            <Clock className="h-3.5 w-3.5 text-slate-500" />
            <span>
              {weekday} · {formatIstHm(referenceTimeIso)}
            </span>
          </div>

          <div
            role="group"
            aria-label="Schedule clock scrubber"
            className="inline-flex items-center rounded-xl border border-slate-200 bg-slate-100 p-0.5"
          >
            {presets.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => onSelectPreset(p.id)}
                className={`px-2.5 py-1 text-[11px] font-semibold rounded-lg transition-colors cursor-pointer ${
                  !isAutoAdvancing && activePreset === p.id
                    ? 'bg-slate-900 text-white shadow-xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={onToggleAutoAdvance}
            title="Advance simulation clock by +15m every 3s so newly departing trains spawn and arriving trains disappear live"
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-xl border text-[11px] font-semibold transition-colors cursor-pointer ${
              isAutoAdvancing
                ? 'bg-emerald-600 border-emerald-600 text-white shadow-xs'
                : 'bg-white border-slate-200 text-slate-700 hover:bg-slate-50'
            }`}
          >
            {isAutoAdvancing ? (
              <>
                <Pause className="h-3 w-3" />
                Running Clock (+15m/step)
              </>
            ) : (
              <>
                <Play className="h-3 w-3" />
                Run Day Clock
              </>
            )}
          </button>
        </div>

        {/* Right: 24-hour Departure Waves Sparkline */}
        <div className="flex items-center gap-3">
          <div
            className="flex items-end gap-0.5 h-6"
            aria-label="24-hour departure wave distribution"
          >
            {buckets.map((b) => {
              const pct = Math.max(15, Math.round((b.departing_count / maxDep) * 100));
              const isNow = b.hour === curHour;
              return (
                <div
                  key={b.hour}
                  title={`${b.label}: ${b.departing_count} departing · ${b.active_en_route_count} active`}
                  style={{ height: `${pct}%` }}
                  className={`w-1.5 rounded-xs transition-all ${
                    isNow ? 'bg-amber-500' : 'bg-slate-300 hover:bg-slate-400'
                  }`}
                />
              );
            })}
          </div>
          <span className="text-[11px] font-medium text-slate-600 tabular-nums">
            24h Waves:{' '}
            <strong className="text-slate-900">{departingThisHour} departing</strong> this hr
          </span>
        </div>
      </div>

      {/* Live Map Spawn / Removal Lifecycle Ticker */}
      {(newlyDepartedCount > 0 || recentlyCompletedCount > 0) && (
        <div className="flex flex-wrap items-center gap-3 pt-1.5 border-t border-slate-100 text-[11px] text-slate-600">
          <span className="inline-flex items-center gap-1 font-semibold text-slate-800">
            <FastForward className="h-3 w-3 text-slate-500" />
            Live Schedule Lifecycle (last 15m):
          </span>
          <span className="px-2 py-0.5 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-800 font-semibold tabular-nums">
            +{newlyDepartedCount} Spawned on Map
            {spawnedSample
              ? ` (${spawnedSample.train_id} @ ${spawnedSample.station_code} ${spawnedSample.time_hhmm})`
              : ''}
          </span>
          <span className="px-2 py-0.5 rounded-full bg-slate-100 border border-slate-200 text-slate-700 font-semibold tabular-nums">
            −{recentlyCompletedCount} Completed &amp; Removed
            {completedSample
              ? ` (${completedSample.train_id} @ ${completedSample.station_code} ${completedSample.time_hhmm})`
              : ''}
          </span>
        </div>
      )}
    </div>
  );
}
