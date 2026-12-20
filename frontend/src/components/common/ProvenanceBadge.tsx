import { AlertTriangle, Database, Radio, Sparkles, Users } from 'lucide-react';
import type { FreshnessStatus, SourceType } from '../../types/api';

interface ProvenanceBadgeProps {
  sourceType: SourceType;
  freshness?: FreshnessStatus;
  compact?: boolean;
}

const SOURCE_STYLES: Record<SourceType, { bg: string; label: string }> = {
  LIVE: {
    bg: 'bg-emerald-50 text-emerald-800 border-emerald-200',
    label: 'LIVE',
  },
  CROWDSOURCED: {
    bg: 'bg-indigo-50 text-indigo-800 border-indigo-200',
    label: 'CROWDSOURCED (UNVERIFIED)',
  },
  HISTORICAL: {
    bg: 'bg-sky-50 text-sky-800 border-sky-200',
    label: 'HISTORICAL',
  },
  SIMULATED: {
    bg: 'bg-amber-50 text-amber-800 border-amber-300',
    label: 'SIMULATED',
  },
};

export function ProvenanceBadge({ sourceType, freshness, compact = false }: ProvenanceBadgeProps) {
  const style = SOURCE_STYLES[sourceType];

  const Icon =
    sourceType === 'LIVE'
      ? Radio
      : sourceType === 'CROWDSOURCED'
        ? Users
        : sourceType === 'HISTORICAL'
          ? Database
          : Sparkles;

  return (
    <span className="inline-flex items-center gap-1.5">
      <span
        className={`inline-flex items-center gap-1 rounded-full border font-semibold tracking-wide ${style.bg} ${
          compact ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-0.5 text-xs'
        }`}
      >
        <Icon className="h-3 w-3" />
        {style.label}
      </span>
      {freshness === 'STALE' && (
        <span
          className={`inline-flex items-center gap-1 rounded-full border border-orange-300 bg-orange-100 font-semibold text-orange-900 ${
            compact ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-0.5 text-xs'
          }`}
        >
          <AlertTriangle className="h-3 w-3" />
          STALE
        </span>
      )}
    </span>
  );
}
