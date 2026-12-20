import { AlertOctagon, AlertTriangle, CheckCircle2, Clock, Headphones } from 'lucide-react';
import type { ConnectionAssessment, RiskBand } from '../../types/api';
import { formatLocalTime } from '../../utils/timeFormat';

interface ConnectionAssessmentCardProps {
  connection: ConnectionAssessment | null;
  onOpenHelpline?: () => void;
}

const PASSENGER_VERDICTS: Record<
  RiskBand,
  {
    badgeLabel: string;
    headline: (depTime: string) => string;
    bg: string;
    border: string;
    text: string;
    badge: string;
  }
> = {
  SAFE: {
    badgeLabel: 'SAFE CONNECTION',
    headline: (depTime) => `Plenty of time to catch your ${depTime} train`,
    bg: 'bg-emerald-50/80',
    border: 'border-emerald-200',
    text: 'text-emerald-950',
    badge: 'bg-emerald-600 text-white',
  },
  AT_RISK: {
    badgeLabel: 'TIGHT CONNECTION',
    headline: (depTime) => `You may miss your ${depTime} train`,
    bg: 'bg-amber-50/80',
    border: 'border-amber-300',
    text: 'text-amber-950',
    badge: 'bg-amber-500 text-white',
  },
  HIGH_RISK: {
    badgeLabel: 'LIKELY MISSED',
    headline: (depTime) => `Expected to arrive too late for your ${depTime} train`,
    bg: 'bg-red-50/80',
    border: 'border-red-300',
    text: 'text-red-950',
    badge: 'bg-red-600 text-white',
  },
  DEPARTED: {
    badgeLabel: 'ALREADY DEPARTED',
    headline: (depTime) => `Your ${depTime} connecting train has already left`,
    bg: 'bg-slate-100',
    border: 'border-slate-300',
    text: 'text-slate-900',
    badge: 'bg-slate-700 text-white',
  },
};

export function ConnectionAssessmentCard({
  connection,
  onOpenHelpline,
}: ConnectionAssessmentCardProps) {
  if (!connection) {
    return (
      <section className="bg-white rounded-2xl border border-slate-200 p-5 shadow-xs">
        <h2 className="text-sm font-bold text-slate-900">Connecting Train</h2>
        <p className="text-xs text-slate-500 mt-1.5">
          No connecting train was added for this trip.
        </p>
      </section>
    );
  }

  const cfg = PASSENGER_VERDICTS[connection.risk_band];
  const depTime = formatLocalTime(connection.departure_at);
  const Icon =
    connection.risk_band === 'SAFE'
      ? CheckCircle2
      : connection.risk_band === 'AT_RISK'
        ? AlertTriangle
        : connection.risk_band === 'HIGH_RISK'
          ? AlertOctagon
          : Clock;

  return (
    <section className={`rounded-2xl border p-5 shadow-xs space-y-3 ${cfg.bg} ${cfg.border}`}>
      <div className="flex items-center justify-between gap-2">
        <span
          className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-bold tracking-wide ${cfg.badge}`}
        >
          <Icon className="h-3.5 w-3.5" />
          {cfg.badgeLabel}
        </span>
        <span className="text-xs font-medium text-slate-600">
          Needs {connection.minimum_transfer_minutes} min to switch
        </span>
      </div>

      <h2 className={`text-lg font-bold leading-snug ${cfg.text}`}>{cfg.headline(depTime)}</h2>

      <p className="text-xs text-slate-700 leading-relaxed">
        {connection.risk_band === 'SAFE'
          ? 'Even if the train runs slightly slower, you still have enough time to switch platforms.'
          : connection.risk_band === 'AT_RISK'
            ? 'If the train arrives on the earlier side you will make it, but any extra delay risks missing it.'
            : connection.risk_band === 'HIGH_RISK'
              ? 'Consider taking a later train below rather than rushing the connection.'
              : 'Look for a later departure below.'}
      </p>

      {connection.risk_band !== 'SAFE' && onOpenHelpline && (
        <div className="pt-1 flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onOpenHelpline}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white border border-slate-300 hover:bg-slate-50 text-xs font-bold text-slate-900 cursor-pointer"
          >
            <Headphones className="h-3.5 w-3.5 text-emerald-700" />
            Call 14646 / TDR Refund &amp; 139 Help
          </button>
        </div>
      )}
    </section>
  );
}
