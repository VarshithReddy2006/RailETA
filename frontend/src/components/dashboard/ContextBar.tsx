import { useState } from 'react';
import { Check, Copy, Clock } from 'lucide-react';
import type { JourneyPlanResponse } from '../../types/api';
import { formatLocalDateTime } from '../../utils/timeFormat';
import { ProvenanceBadge } from '../common/ProvenanceBadge';

interface ContextBarProps {
  data: JourneyPlanResponse;
}

export function ContextBar({ data }: ContextBarProps) {
  const [copied, setCopied] = useState(false);
  const isCrowdsourced =
    data.source.type === 'CROWDSOURCED' ||
    Boolean(data.warnings?.includes('PASSENGER_REPORTED_ANCHOR'));

  const handleCopyId = async () => {
    try {
      await navigator.clipboard.writeText(data.journey_id);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard API may be unavailable in restricted contexts
    }
  };

  return (
    <div className="bg-white rounded-2xl border border-slate-200 p-4 sm:p-5 flex flex-wrap items-center justify-between gap-4 shadow-xs">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="text-lg sm:text-xl font-bold text-slate-900 tracking-tight">
            {data.train_id} · {data.origin_station} → {data.destination_station}
          </h1>
          <ProvenanceBadge
            sourceType={isCrowdsourced ? 'CROWDSOURCED' : data.source.type}
            freshness={data.source.freshness}
          />
          {data.scenario_source === 'ADMIN_BROADCAST' && (
            <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800 border border-amber-200">
              Admin Corridor Weather Broadcast
            </span>
          )}
          {data.scenario_source === 'GEO_WEATHER' && (
            <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2.5 py-0.5 text-[11px] font-semibold text-sky-800 border border-sky-200">
              Live 25-Zone Open-Meteo Route Weather
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
          <span>Journey Date: {data.journey_date}</span>
          {data.source.observed_at && (
            <span className="inline-flex items-center gap-1">
              <Clock className="h-3.5 w-3.5 text-slate-400" />
              Observed: <strong className="text-slate-700">{formatLocalDateTime(data.source.observed_at)}</strong>
            </span>
          )}
          <span className="inline-flex items-center gap-1">
            {!data.source.observed_at && <Clock className="h-3.5 w-3.5 text-slate-400" />}
            Retrieved: <strong className="text-slate-700">{formatLocalDateTime(data.source.retrieved_at)}</strong>
          </span>
          <span>Source: {data.source.name}</span>
        </div>
        {isCrowdsourced && (
          <p className="text-xs font-medium text-indigo-800">
            Based on a passenger check-in; verify with NTES or 139.
          </p>
        )}
      </div>

      <div className="flex items-center gap-2">
        <span className="text-xs text-slate-500">Journey ID:</span>
        <code className="px-2.5 py-1 rounded-lg bg-slate-100 border border-slate-200 text-xs font-mono font-semibold text-slate-800">
          {data.journey_id}
        </code>
        <button
          type="button"
          onClick={handleCopyId}
          title="Copy Journey ID"
          className="p-1.5 rounded-lg border border-slate-200 hover:bg-slate-100 text-slate-600 transition-colors cursor-pointer"
        >
          {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
        </button>
      </div>
    </div>
  );
}
