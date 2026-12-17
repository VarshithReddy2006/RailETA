import { useState } from 'react';
import { ChevronDown, ChevronUp, Info, ShieldAlert } from 'lucide-react';
import type {
  AlertSubscriptionRequest,
  AlertSubscriptionResponse,
  JourneyPlanResponse,
} from '../../types/api';
import { formatLocalDateTime, formatLocalTime, formatSignedMinutes, getLocalTimezoneShort } from '../../utils/timeFormat';
import { AlertSubscriptionCard } from './AlertSubscriptionCard';

interface DetailsDrawerProps {
  data: JourneyPlanResponse;
  onSubscribeAlert: (payload: AlertSubscriptionRequest) => Promise<AlertSubscriptionResponse>;
}

export function DetailsDrawer({ data, onSubscribeAlert }: DetailsDrawerProps) {
  const [isOpen, setIsOpen] = useState(false);
  const tz = getLocalTimezoneShort();

  return (
    <section className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
      <button
        type="button"
        onClick={() => setIsOpen((v) => !v)}
        aria-expanded={isOpen}
        className="w-full px-5 py-3.5 flex items-center justify-between gap-3 text-left hover:bg-slate-50 transition-colors cursor-pointer"
      >
        <div className="flex items-center gap-2">
          <Info className="h-4 w-4 text-slate-600" />
          <span className="text-sm font-semibold text-slate-900">
            {isOpen ? 'Hide' : 'Show'} More Details, Station Timetable &amp; Email Alerts
          </span>
        </div>
        {isOpen ? (
          <ChevronUp className="h-4 w-4 text-slate-500" />
        ) : (
          <ChevronDown className="h-4 w-4 text-slate-500" />
        )}
      </button>

      {isOpen && (
        <div className="border-t border-slate-200 p-5 space-y-6 bg-slate-50/50">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
            {/* 1. Why Is It Delayed? */}
            <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-3">
              <h3 className="text-sm font-bold text-slate-900">Why Is It Delayed?</h3>
              <ul className="space-y-2.5">
                {data.drivers.map((d) => (
                  <li key={d.factor} className="rounded-lg bg-slate-50 border border-slate-100 p-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-900">{d.factor}</span>
                      <span className="text-[11px] font-bold tabular-nums px-2 py-0.5 rounded bg-slate-200/80 text-slate-800">
                        {d.impact_label}
                      </span>
                    </div>
                    <p className="text-xs text-slate-600 mt-1">{d.description}</p>
                  </li>
                ))}
              </ul>
            </div>

            {/* 2. Station Timetable & Technical Quantiles */}
            <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-3">
              <h3 className="text-sm font-bold text-slate-900">
                Station Timetable ({data.sections.length} stops · {tz})
              </h3>
              <div className="overflow-x-auto max-h-64 overflow-y-auto pr-1">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 text-slate-500">
                      <th className="py-1.5 pr-2 font-semibold">Station</th>
                      <th className="py-1.5 px-2 font-semibold">Sched</th>
                      <th className="py-1.5 px-2 font-semibold">Expected</th>
                      <th className="py-1.5 pl-2 font-semibold text-right">Delay</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 tabular-nums">
                    {data.sections.map((st) => (
                      <tr key={st.station_code}>
                        <td className="py-1.5 pr-2 font-semibold text-slate-900">
                          {st.station_code}
                        </td>
                        <td className="py-1.5 px-2 text-slate-500">
                          {formatLocalTime(st.scheduled_arrival)}
                        </td>
                        <td className="py-1.5 px-2 font-semibold text-slate-900">
                          {formatLocalTime(st.predicted_p50)}
                        </td>
                        <td className="py-1.5 pl-2 text-right text-slate-700">
                          {formatSignedMinutes(st.delay_minutes_p50)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="rounded-lg bg-slate-100 p-2.5 text-[11px] text-slate-600 space-y-1 font-mono">
                <div>
                  Quantiles: P10 {formatLocalTime(data.arrival.p10)} · P50{' '}
                  {formatLocalTime(data.arrival.p50)} · P90 {formatLocalTime(data.arrival.p90)}
                </div>
                <div>
                  Method: {data.method} ({data.model_version})
                </div>
                <div>
                  Observed: {formatLocalDateTime(data.source.observed_at)} · Retrieved:{' '}
                  {formatLocalDateTime(data.source.retrieved_at)}
                </div>
              </div>
            </div>

            {/* 3. Email Alerts (AWS SNS) */}
            <div className="space-y-3">
              <AlertSubscriptionCard onSubscribe={onSubscribeAlert} />
              <p className="text-[11px] text-slate-500 flex items-start gap-1.5 px-1">
                <ShieldAlert className="h-3.5 w-3.5 text-slate-400 shrink-0 mt-0.5" />
                RailETA is passenger decision support only. Always verify official train status and
                platforms with railway staff or NTES.
              </p>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
