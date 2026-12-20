import { useState } from 'react';
import { Check, Copy } from 'lucide-react';
import type { JourneyPlanResponse } from '../../types/api';

interface ContextBarProps {
  data: JourneyPlanResponse;
}

function formatJourneyDate(isoDate: string): string {
  const parsed = new Date(`${isoDate}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return isoDate;
  return new Intl.DateTimeFormat(undefined, {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  }).format(parsed);
}

export function ContextBar({ data }: ContextBarProps) {
  const [copied, setCopied] = useState(false);

  const originName = data.sections[0]?.station_name;
  const destName = data.sections[data.sections.length - 1]?.station_name;
  const originLabel = originName ? `${originName} (${data.origin_station})` : data.origin_station;
  const destLabel = destName ? `${destName} (${data.destination_station})` : data.destination_station;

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
    <div className="bg-white rounded-2xl border border-slate-200 px-5 py-4 flex flex-wrap items-center justify-between gap-3 shadow-xs">
      <div className="space-y-0.5">
        <h1 className="text-lg sm:text-xl font-bold text-slate-900 tracking-tight">
          Train {data.train_id}
        </h1>
        <p className="text-xs sm:text-sm text-slate-600">
          {originLabel} → {destLabel} · {formatJourneyDate(data.journey_date)}
        </p>
      </div>

      <button
        type="button"
        onClick={handleCopyId}
        title="Copy Trip ID so you can reopen this trip later"
        className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 text-[11px] font-medium text-slate-600 transition-colors cursor-pointer"
      >
        {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5 text-slate-400" />}
        <span>{copied ? 'Trip ID Copied' : `Trip ID: ${data.journey_id}`}</span>
      </button>
    </div>
  );
}
